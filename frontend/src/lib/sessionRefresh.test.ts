import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, getStoredExpiry, setWorkspaceSession, storeToken } from "./api";
import {
  ACTIVITY_WINDOW_MS, isRotationOf, LEASE_KEY, recordRotation, refreshBeforeUpload, REFRESH_LEAD_MS, refreshDue,
  refreshRetryable, ROTATION_KEY, tokenFingerprint, UPLOAD_REFRESH_LEAD_MS, uploadInProgress, whileUploading,
  withRefreshLock,
} from "./sessionRefresh";

const storage = new Map<string, string>();
const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  storage.clear();
  vi.stubGlobal("window", {
    location: { origin: "https://workspace.example" },
    localStorage: {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
      removeItem: (key: string) => storage.delete(key),
    },
  });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  setWorkspaceSession(null);
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

describe("rotation records", () => {
  it("fingerprints deterministically without containing the token", () => {
    expect(tokenFingerprint("secret-token")).toBe(tokenFingerprint("secret-token"));
    expect(tokenFingerprint("secret-token")).not.toBe(tokenFingerprint("secret-tokeN"));
    expect(tokenFingerprint("secret-token")).toMatch(/^[0-9a-f]{16}$/);
    recordRotation("secret-token", "next-secret");
    expect(storage.get(ROTATION_KEY)).not.toContain("secret");
  });

  it("follows a chain of rotations of the same session, and nothing else", () => {
    recordRotation("a", "b");
    recordRotation("b", "c");
    expect(isRotationOf("a", "b")).toBe(true);
    expect(isRotationOf("a", "c")).toBe(true);
    expect(isRotationOf("c", "a")).toBe(false);
    expect(isRotationOf("a", "other-account")).toBe(false);
    expect(isRotationOf("a", "a")).toBe(false);
    expect(isRotationOf("", "b")).toBe(false);
  });

  it("keeps only recent rotations and survives an unreadable record", () => {
    for (let index = 0; index < 8; index += 1) recordRotation(`t${index}`, `t${index + 1}`);
    expect(JSON.parse(storage.get(ROTATION_KEY) ?? "[]")).toHaveLength(5);
    expect(isRotationOf("t0", "t1")).toBe(false);
    expect(isRotationOf("t3", "t8")).toBe(true);
    storage.set(ROTATION_KEY, "{not json");
    expect(isRotationOf("t3", "t8")).toBe(false);
    recordRotation("x", "y");
    expect(isRotationOf("x", "y")).toBe(true);
  });
});

describe("test environment", () => {
  it("starts without Web Locks whatever the Node version (src/test/setup.ts)", () => {
    expect(navigator.locks).toBeUndefined();
  });
});

describe("refresh lock", () => {
  it("runs tasks one at a time when the browser offers locks", async () => {
    let tail = Promise.resolve();
    const request = vi.fn((_name: string, task: () => Promise<unknown>) => {
      const run = tail.then(task);
      tail = run.then(() => undefined, () => undefined);
      return run;
    });
    vi.stubGlobal("navigator", { locks: { request } });
    const order: string[] = [];
    let release!: () => void;
    const first = withRefreshLock(async () => {
      order.push("first start");
      await new Promise<void>((resolve) => { release = resolve; });
      order.push("first end");
      return 1;
    });
    const second = withRefreshLock(async () => { order.push("second"); return 2; });
    await vi.waitFor(() => expect(order).toEqual(["first start"]));
    release();
    await expect(Promise.all([first, second])).resolves.toEqual([1, 2]);
    expect(order).toEqual(["first start", "first end", "second"]);
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("still runs without the Web Locks API", async () => {
    vi.stubGlobal("navigator", {});
    await expect(withRefreshLock(async () => "done")).resolves.toBe("done");
    expect(storage.has(LEASE_KEY)).toBe(false);
  });

  it("serialises tasks through a storage lease without the Web Locks API", async () => {
    vi.stubGlobal("navigator", {});
    const order: string[] = [];
    let release!: () => void;
    const first = withRefreshLock(async () => {
      order.push("first start");
      expect(storage.has(LEASE_KEY)).toBe(true);
      await new Promise<void>((resolve) => { release = resolve; });
      order.push("first end");
      return 1;
    });
    await vi.waitFor(() => expect(order).toEqual(["first start"]));
    const second = withRefreshLock(async () => { order.push("second"); return 2; });
    await new Promise((resolve) => setTimeout(resolve, 250));
    expect(order).toEqual(["first start"]);
    release();
    await expect(Promise.all([first, second])).resolves.toEqual([1, 2]);
    expect(order).toEqual(["first start", "first end", "second"]);
    expect(storage.has(LEASE_KEY)).toBe(false);
  });

  it("waits for a stuck lease at most its lifetime, and ignores an expired one", async () => {
    vi.stubGlobal("navigator", {});
    vi.useFakeTimers();
    try {
      storage.set(LEASE_KEY, JSON.stringify({ owner: "other-tab", until: Date.now() + 15_000 }));
      let ran = false;
      const waiting = withRefreshLock(async () => { ran = true; });
      await vi.advanceTimersByTimeAsync(14_000);
      expect(ran).toBe(false);
      await vi.advanceTimersByTimeAsync(1_500);
      await waiting;
      expect(ran).toBe(true);
      storage.set(LEASE_KEY, JSON.stringify({ owner: "other-tab", until: Date.now() - 1 }));
      const expired = withRefreshLock(async () => "free");
      await vi.advanceTimersByTimeAsync(100);
      await expect(expired).resolves.toBe("free");
    } finally {
      vi.useRealTimers();
    }
  });
});

/** Web Locks with exclusive and shared modes, held locks visible to `query` as in another tab. */
function fakeLocks() {
  const tails = new Map<string, Promise<unknown>>();
  const held: { name: string; mode: string }[] = [];
  const request = vi.fn((name: string, ...rest: unknown[]) => {
    const task = rest[rest.length - 1] as () => Promise<unknown>;
    const mode = rest.length > 1 ? (rest[0] as { mode: string }).mode : "exclusive";
    const run = async () => {
      const lock = { name, mode };
      held.push(lock);
      try {
        return await task();
      } finally {
        held.splice(held.indexOf(lock), 1);
      }
    };
    if (mode === "shared") return run();
    const result = (tails.get(name) ?? Promise.resolve()).then(run);
    tails.set(name, result.catch(() => undefined));
    return result;
  });
  const query = vi.fn(async () => ({ held: [...held], pending: [] }));
  return { request, query };
}

describe("uploads in flight", () => {
  it("are seen in this tab while they run", async () => {
    vi.stubGlobal("navigator", {});
    let finish: (() => void) | undefined;
    const upload = whileUploading(() => new Promise<void>((resolve) => { finish = resolve; }));
    await expect(uploadInProgress()).resolves.toBe(true);
    await vi.waitFor(() => expect(finish).toBeDefined());
    finish?.();
    await upload;
    await expect(uploadInProgress()).resolves.toBe(false);
  });

  it("are seen in other tabs through the shared upload lock", async () => {
    const query = vi.fn(async () => ({ held: [{ name: "vlm-annotate.upload", mode: "shared" }], pending: [] }));
    vi.stubGlobal("navigator", { locks: { query } });
    await expect(uploadInProgress()).resolves.toBe(true);
    query.mockResolvedValueOnce({ held: [{ name: "vlm-annotate.session-refresh", mode: "exclusive" }], pending: [] });
    await expect(uploadInProgress()).resolves.toBe(false);
  });

  it("release the upload lock even when the upload fails", async () => {
    const locks = fakeLocks();
    vi.stubGlobal("navigator", { locks });
    await expect(whileUploading(async () => { throw new Error("network"); })).rejects.toThrow("network");
    await expect(uploadInProgress()).resolves.toBe(false);
    expect(locks.request.mock.calls.map(([name]) => name)).toEqual(["vlm-annotate.session-refresh", "vlm-annotate.upload"]);
    expect(locks.request.mock.calls[1][1]).toEqual({ mode: "shared" });
  });

  it("start only after a refresh already under way, so they read its token", async () => {
    vi.stubGlobal("navigator", { locks: fakeLocks() });
    const order: string[] = [];
    let finishRefresh: (() => void) | undefined;
    const refresh = withRefreshLock(async () => {
      order.push("refresh start");
      await new Promise<void>((resolve) => { finishRefresh = resolve; });
      order.push("refresh end");
    });
    const upload = whileUploading(async () => { order.push("upload"); });
    await vi.waitFor(() => expect(finishRefresh).toBeDefined());
    await new Promise((resolve) => { setTimeout(resolve, 10); });
    expect(order).toEqual(["refresh start"]);
    finishRefresh?.();
    await Promise.all([refresh, upload]);
    expect(order).toEqual(["refresh start", "refresh end", "upload"]);
  });

  it("hold the upload lock before a later refresh can look", async () => {
    const locks = fakeLocks();
    vi.stubGlobal("navigator", { locks });
    let finish: (() => void) | undefined;
    const upload = whileUploading(() => new Promise<void>((resolve) => { finish = resolve; }));
    const seen = await withRefreshLock(async () => (await locks.query()).held.map(({ name }) => name));
    expect(seen).toContain("vlm-annotate.upload");
    await vi.waitFor(() => expect(finish).toBeDefined());
    finish?.();
    await upload;
  });
});

describe("refresh before an upload", () => {
  const expiry = 10 * 60 * 60_000;

  it.each([
    ["more than an hour before expiry", expiry - UPLOAD_REFRESH_LEAD_MS - 1, false],
    ["within the hour", expiry - UPLOAD_REFRESH_LEAD_MS, true],
    ["after expiry", expiry + 60_000, true],
  ])("%s", (_label, now, due) => {
    expect(refreshBeforeUpload(now, expiry)).toBe(due);
  });

  it("never refreshes without a known expiry", () => {
    expect(refreshBeforeUpload(expiry, null)).toBe(false);
  });
});

describe("refresh failures", () => {
  it.each([0, 408, 429, 500, 503])("%i may succeed later: the session is kept", (status) => {
    expect(refreshRetryable(status)).toBe(true);
  });

  it.each([200, 400, 401, 403, 404, 422])("%i will not: the session ends", (status) => {
    expect(refreshRetryable(status)).toBe(false);
  });
});

describe("session expiry on the local clock", () => {
  const user = {
    id: 1, email: "person@example.test", full_name: "Test Person", role: "annotator",
    created_at: "2026-11-23T12:00:00Z", is_active: true,
  };
  const session = (date: string | null) => {
    const headers = new Headers({ "Content-Type": "application/json" });
    if (date) headers.set("Date", date);
    return new Response(JSON.stringify({
      access_token: "fresh", token_type: "bearer", expires_at: "2026-12-12T12:00:00Z", user,
    }), { status: 200, headers });
  };

  it("shifts the server's expiry by the clock difference seen in the Date header", async () => {
    // The server says it is 00:00; this browser's clock is 3 h ahead.
    vi.useFakeTimers({ now: Date.parse("2026-12-12T03:00:00Z"), toFake: ["Date"] });
    try {
      fetchMock.mockResolvedValueOnce(session("Sat, 12 Dec 2026 00:00:00 GMT"));
      const response = await api.refresh("old");
      expect(response.expires_at).toBe("2026-12-12T12:00:00Z");
      expect(response.localExpiresAt).toBe("2026-12-12T15:00:00.000Z");
      storeToken(response.access_token, response.localExpiresAt);
      expect(getStoredExpiry()).toBe(Date.parse("2026-12-12T15:00:00Z"));
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the server's expiry without a readable Date header", async () => {
    fetchMock.mockResolvedValueOnce(session(null));
    const response = await api.refresh("old");
    expect(response.localExpiresAt).toBe("2026-12-12T12:00:00Z");
  });
});

describe("proactive refresh timing", () => {
  const expiry = 10 * 60 * 60_000;

  it.each([
    ["long before expiry", expiry - REFRESH_LEAD_MS - 1, expiry - REFRESH_LEAD_MS - 1, false],
    ["within the lead, active", expiry - REFRESH_LEAD_MS, expiry - REFRESH_LEAD_MS - 1_000, true],
    ["after expiry, active", expiry + 60_000, expiry, true],
    ["within the lead, idle", expiry - 60_000, expiry - 60_000 - ACTIVITY_WINDOW_MS - 1, false],
  ])("%s", (_label, now, lastActivity, due) => {
    expect(refreshDue(now, expiry, lastActivity)).toBe(due);
  });

  it("never refreshes without a known expiry", () => {
    expect(refreshDue(Date.now(), null, Date.now())).toBe(false);
  });
});

describe("rotation made by another tab", () => {
  const reply = (status: number, body: unknown) => Response.json(body, { status });
  const bearer = (call: number) => new Headers(fetchMock.mock.calls[call]?.[1]?.headers).get("Authorization");

  it("moves the workspace to the recorded successor instead of closing it", async () => {
    storeToken("tab-old");
    setWorkspaceSession("tab-old");
    recordRotation("tab-old", "tab-new");
    storeToken("tab-new");
    fetchMock.mockResolvedValueOnce(reply(200, []));
    await expect(api.listDatasets()).resolves.toEqual([]);
    expect(bearer(0)).toBe("Bearer tab-new");
  });

  it("accepts a late answer to a request sent before the other tab rotated", async () => {
    storeToken("late-old");
    setWorkspaceSession("late-old");
    let finish!: (response: Response) => void;
    fetchMock.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const pending = api.listDatasets();
    recordRotation("late-old", "late-new");
    storeToken("late-new");
    finish(reply(200, []));
    await expect(pending).resolves.toEqual([]);
  });

  it("sends a rejected request again with the other tab's token", async () => {
    storeToken("reject-old");
    setWorkspaceSession("reject-old");
    let finish!: (response: Response) => void;
    fetchMock.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const pending = api.listDatasets();
    recordRotation("reject-old", "reject-new");
    storeToken("reject-new");
    fetchMock.mockResolvedValueOnce(reply(200, []));
    finish(reply(401, {}));
    await expect(pending).resolves.toEqual([]);
    expect(bearer(1)).toBe("Bearer reject-new");
  });

  it("still closes the workspace for another account's token", async () => {
    storeToken("mine");
    setWorkspaceSession("mine");
    recordRotation("someone-else", "theirs");
    storeToken("theirs");
    await expect(api.listDatasets()).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
