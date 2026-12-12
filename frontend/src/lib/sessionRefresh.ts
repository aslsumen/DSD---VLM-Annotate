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
const ROTATION_HISTORY = 5;

/** Refresh this long before the session expires... */
export const REFRESH_LEAD_MS = 15 * 60_000;
/** ...and only if the user was active this recently, so idle sessions still expire. */
export const ACTIVITY_WINDOW_MS = 15 * 60_000;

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

/** Runs `task` while no other tab of this browser refreshes. */
export function withRefreshLock<T>(task: () => Promise<T>): Promise<T> {
  const locks = typeof navigator === "undefined" ? undefined : navigator.locks;
  return locks ? locks.request(LOCK_NAME, task) as Promise<T> : task();
}

/** Whether an active user's session is close enough to expiry to refresh it now. */
export function refreshDue(now: number, expiresAt: number | null, lastActivity: number): boolean {
  return expiresAt !== null && now >= expiresAt - REFRESH_LEAD_MS && now - lastActivity <= ACTIVITY_WINDOW_MS;
}
