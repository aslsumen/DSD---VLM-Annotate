/**
 * Cross-tab coordination and timing for session refresh (NFR-13).
 *
 * A refresh revokes the old token at once, so two tabs refreshing the same
 * session would race: the loser gets a 401 and would sign out. Tabs therefore
 * refresh under one browser lock, and the winner records the rotation so the
 * other tabs adopt the new token instead of treating it as another account.
 */

/** Recent rotations, as fingerprints only: never a token. */
export const ROTATION_KEY = "vlm-annotate.session-rotations";
const LOCK_NAME = "vlm-annotate.session-refresh";
/** Held (shared) by every video upload: the server checks an upload's token only after its body. */
const UPLOAD_LOCK = "vlm-annotate.upload";
/** Fallback when Web Locks are missing (plain HTTP is not a secure context). */
export const LEASE_KEY = "vlm-annotate.session-refresh-lease";
/** Longer than a refresh request's 10 s timeout. */
const LEASE_MS = 15_000;
const LEASE_POLL_MS = 100;
const ROTATION_HISTORY = 5;

/** Refresh this long before the session expires... */
export const REFRESH_LEAD_MS = 15 * 60_000;
/** ...and only if the user was active this recently, so idle sessions still expire. */
export const ACTIVITY_WINDOW_MS = 15 * 60_000;
/** An upload starting this close to expiry refreshes first: its token is checked only after the whole body. */
export const UPLOAD_REFRESH_LEAD_MS = 60 * 60_000;

/** Non-secret 64-bit FNV-1a fingerprint: identifies a token without storing it. */
export function tokenFingerprint(token: string): string {
  let low = 0x811c9dc5;
  let high = 0xcbf29ce4;
  for (let index = 0; index < token.length; index += 1) {
    const code = token.charCodeAt(index);
    low = Math.imul(low ^ code, 0x01000193) >>> 0;
    high = Math.imul(high ^ code ^ (low >>> 24), 0x01000193) >>> 0;
  }
  return high.toString(16).padStart(8, "0") + low.toString(16).padStart(8, "0");
}

interface Rotation { from: string; to: string }

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

function readRotations(): Rotation[] {
  try {
    const value: unknown = JSON.parse(storage()?.getItem(ROTATION_KEY) ?? "[]");
    return Array.isArray(value)
      ? value.filter((entry): entry is Rotation => typeof entry?.from === "string" && typeof entry?.to === "string")
      : [];
  } catch {
    return [];
  }
}

/** Call before storing `to`: other tabs read the record when the token changes. */
export function recordRotation(from: string, to: string): void {
  const entry = { from: tokenFingerprint(from), to: tokenFingerprint(to) };
  try {
    storage()?.setItem(ROTATION_KEY, JSON.stringify([...readRotations(), entry].slice(-ROTATION_HISTORY)));
  } catch {
    // Without the record, other tabs reopen their workspace: slower, still correct.
  }
}

/** True when `to` was reached from `from` through recorded rotations of the same session. */
export function isRotationOf(from: string, to: string): boolean {
  if (!from || !to || from === to) return false;
  const rotations = readRotations();
  const target = tokenFingerprint(to);
  let current = tokenFingerprint(from);
  for (let hop = 0; hop < rotations.length; hop += 1) {
    const next = rotations.find((entry) => entry.from === current);
    if (!next) return false;
    if (next.to === target) return true;
    current = next.to;
  }
  return false;
}

function webLocks(): LockManager | undefined {
  return typeof navigator === "undefined" ? undefined : navigator.locks;
}

/** Runs `task` while no other tab of this browser refreshes. */
export function withRefreshLock<T>(task: () => Promise<T>): Promise<T> {
  const locks = webLocks();
  return locks ? locks.request(LOCK_NAME, task) as Promise<T> : withStorageLease(task);
}

interface Lease { owner: string; until: number }

function readLease(): Lease | null {
  try {
    const value: unknown = JSON.parse(storage()?.getItem(LEASE_KEY) ?? "null");
    if (typeof value !== "object" || value === null) return null;
    const { owner, until } = value as Partial<Lease>;
    return typeof owner === "string" && typeof until === "number" ? { owner, until } : null;
  } catch {
    return null;
  }
}

const pause = (ms: number) => new Promise<void>((resolve) => { setTimeout(resolve, ms); });

/**
 * Best-effort mutual exclusion through localStorage, for browsers without Web Locks.
 * Not atomic: two tabs may still both win in the same few milliseconds, and a stuck
 * holder is waited for at most LEASE_MS. Each task re-checks the stored token first.
 */
async function withStorageLease<T>(task: () => Promise<T>): Promise<T> {
  const owner = Array.from(crypto.getRandomValues(new Uint32Array(2)), (part) => part.toString(36)).join("");
  const deadline = Date.now() + LEASE_MS;
  for (;;) {
    const lease = readLease();
    if (!lease || lease.until <= Date.now() || lease.owner === owner || Date.now() >= deadline) {
      try {
        storage()?.setItem(LEASE_KEY, JSON.stringify({ owner, until: Date.now() + LEASE_MS }));
      } catch {
        break;
      }
      // Another tab may have written at the same moment: the last write wins, the other waits.
      await pause(LEASE_POLL_MS / 4);
      if (readLease()?.owner === owner || Date.now() >= deadline) break;
    }
    await pause(LEASE_POLL_MS);
  }
  try {
    return await task();
  } finally {
    try {
      if (readLease()?.owner === owner) storage()?.removeItem(LEASE_KEY);
    } catch {
      // The lease expires on its own.
    }
  }
}

let localUploads = 0;

/**
 * Runs a video upload under the shared upload lock, so no tab refreshes the session proactively meanwhile.
 * A refresh already under way finishes first, so the upload reads the token that refresh leaves behind.
 */
export function whileUploading<T>(task: () => Promise<T>): Promise<T> {
  localUploads += 1;
  const locks = webLocks();
  // Without Web Locks: wait for a refresh under way, best effort (another may start right after).
  const run = locks ? uploadAfterRefresh(locks, task) : withRefreshLock(async () => undefined).then(task);
  return run.finally(() => { localUploads -= 1; });
}

/** Takes the upload lock while holding the refresh lock, then lets the refresh lock go. */
function uploadAfterRefresh<T>(locks: LockManager, task: () => Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    void locks.request(LOCK_NAME, () => new Promise<void>((handOver) => {
      locks.request(UPLOAD_LOCK, { mode: "shared" }, () => {
        handOver();
        return task().then(resolve, reject);
      }).catch((failure: unknown) => {
        handOver();
        reject(failure);
      });
    })).catch(reject);
  });
}

/** Whether a video upload is in flight in this tab or, with Web Locks, in any tab of this browser. */
export async function uploadInProgress(): Promise<boolean> {
  if (localUploads > 0) return true;
  const locks = webLocks();
  if (!locks) return false;
  try {
    const state = await locks.query();
    return [...(state.held ?? []), ...(state.pending ?? [])].some((lock) => lock.name === UPLOAD_LOCK);
  } catch {
    return false;
  }
}

/** Whether an upload starting now should refresh the session first. */
export function refreshBeforeUpload(now: number, expiresAt: number | null): boolean {
  return expiresAt !== null && now >= expiresAt - UPLOAD_REFRESH_LEAD_MS;
}

/**
 * Whether a refresh that failed with this status may succeed later: no answer (0), a timeout,
 * rate limiting or a server error. Any other refusal ends the session like a 401.
 */
export function refreshRetryable(status: number): boolean {
  return status === 0 || status === 408 || status === 429 || status >= 500;
}

/** Whether an active user's session is close enough to expiry to refresh it now. */
export function refreshDue(now: number, expiresAt: number | null, lastActivity: number): boolean {
  return expiresAt !== null && now >= expiresAt - REFRESH_LEAD_MS && now - lastActivity <= ACTIVITY_WINDOW_MS;
}
