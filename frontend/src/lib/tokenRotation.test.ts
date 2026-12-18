import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  api, beginTokenRotation, candidateClipUrl, fetchMedia, getStoredExpiry, getStoredToken,
  SESSION_EXPIRY_KEY, setWorkspaceSession, storeToken, watchSessionUnauthorized,
} from "./api";

const user = {
  id: 1, email: "person@example.test", full_name: "Test Person", role: "annotator",
  created_at: "2026-11-23T12:00:00Z", is_active: true,
};
const session = { user, access_token: "rotated", token_type: "bearer", expires_at: "2026-12-13T08:00:00Z" };

const fetchMock = vi.fn<typeof fetch>();
const storage = new Map<string, string>();
const reply = (status: number, body: unknown) => Response.json(body, { status });
const authorization = (call: number) => new Headers(fetchMock.mock.calls[call]?.[1]?.headers).get("Authorization");
const body = (call: number) => JSON.parse(fetchMock.mock.calls[call]?.[1]?.body as string) as unknown;
const held = () => {
  let finish!: (response: Response) => void;
  fetchMock.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  return (response: Response) => finish(response);
};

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
  vi.restoreAllMocks();
});

describe("account endpoints for refresh and reset", () => {
  it("rotates with the presented bearer token and validates the new session", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, session)).mockResolvedValueOnce(reply(200, { user }));
    await expect(api.refresh("current")).resolves.toEqual({ ...session, localExpiresAt: session.expires_at });
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/auth/refresh");
    expect(fetchMock.mock.calls[0]?.[1]?.method).toBe("POST");
    expect(authorization(0)).toBe("Bearer current");
    await expect(api.refresh("current")).rejects.toMatchObject({ code: "INVALID_RESPONSE" });
  });

  it.each(["INVALID_SESSION", "SESSION_EXPIRED"])("surfaces a refused refresh (%s) as a 401", async (code) => {
    fetchMock.mockResolvedValueOnce(reply(401, { code, message: "refused" }));
    await expect(api.refresh("old")).rejects.toMatchObject({ status: 401, code });
  });

  it("requests a reset anonymously and expects the neutral 202", async () => {
    storeToken("signed-in");
    fetchMock.mockResolvedValueOnce(reply(202, { detail: "neutral" })).mockResolvedValueOnce(reply(200, {}));
    await expect(api.requestPasswordReset("person@example.test")).resolves.toBeUndefined();
    expect(authorization(0)).toBeNull();
    expect(body(0)).toEqual({ email: "person@example.test" });
    await expect(api.requestPasswordReset("person@example.test")).rejects.toMatchObject({ code: "INVALID_RESPONSE" });
  });

  it("confirms a reset with the contract field names and keeps the server's error codes", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, { detail: "password updated" }))
      .mockResolvedValueOnce(reply(400, { code: "INVALID_RESET_TOKEN", message: "used" }))
      .mockResolvedValueOnce(reply(422, { code: "PASSWORD_TOO_SHORT", message: "short" }));
    await expect(api.confirmPasswordReset("reset-token", "new-password")).resolves.toBeUndefined();
    expect(authorization(0)).toBeNull();
    expect(body(0)).toEqual({ token: "reset-token", new_password: "new-password" });
    await expect(api.confirmPasswordReset("reset-token", "new-password")).rejects.toMatchObject({ status: 400, code: "INVALID_RESET_TOKEN" });
    await expect(api.confirmPasswordReset("reset-token", "short")).rejects.toMatchObject({ status: 422, code: "PASSWORD_TOO_SHORT" });
  });
});

describe("stored session expiry", () => {
  it("keeps the expiry with its token and drops it with any other token", () => {
    storeToken("first", "2026-12-13T08:00:00Z");
    expect(getStoredExpiry()).toBe(Date.parse("2026-12-13T08:00:00Z"));
    storeToken("second");
    expect(getStoredExpiry()).toBeNull();
    storeToken("third", "2026-12-14T08:00:00Z");
    storeToken("");
    expect(storage.has(SESSION_EXPIRY_KEY)).toBe(false);
    expect(getStoredToken()).toBe("");
  });

  it("ignores an unreadable expiry", () => {
    storage.set(SESSION_EXPIRY_KEY, "not a date");
    expect(getStoredExpiry()).toBeNull();
  });
});

describe("token rotation in an open workspace", () => {
  // Rotation state lives for the page; real tokens never repeat, so neither do these.
  let old = "";
  let next = "";
  let serial = 0;
  beforeEach(() => {
    serial += 1;
    old = `old-${serial}`;
    next = `new-${serial}`;
  });

  it("keeps a request sent with the old token alive and accepts its late answer", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    const finish = held();
    const pending = api.listDatasets();
    const settle = beginTokenRotation(old);
    storeToken(next);
    settle(next);
    expect(fetchMock.mock.calls[0]?.[1]?.signal?.aborted).toBe(false);
    finish(reply(200, []));
    await expect(pending).resolves.toEqual([]);
    fetchMock.mockResolvedValueOnce(reply(200, []));
    await expect(api.listDatasets()).resolves.toEqual([]);
    expect(authorization(1)).toBe(`Bearer ${next}`);
  });

  it("holds a 401 for the old token until the rotation settles, then sends it once with the new token", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    const expire = vi.fn();
    const unsubscribe = watchSessionUnauthorized(expire);
    try {
      const settle = beginTokenRotation(old);
      fetchMock.mockResolvedValueOnce(reply(401, { code: "INVALID_SESSION", message: "revoked" }))
        .mockResolvedValueOnce(reply(201, { export_id: 4 }));
      const pending = api.createExport(1, false);
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      await Promise.resolve();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      storeToken(next);
      settle(next);
      await expect(pending).resolves.toMatchObject({ export_id: 4 });
      expect(authorization(0)).toBe(`Bearer ${old}`);
      expect(authorization(1)).toBe(`Bearer ${next}`);
      expect(body(1)).toEqual(body(0));
      expect(expire).not.toHaveBeenCalled();
    } finally {
      unsubscribe();
    }
  });

  it("retries at once when the rotation already completed", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    const finish = held();
    const pending = api.listDatasets();
    const settle = beginTokenRotation(old);
    storeToken(next);
    settle(next);
    fetchMock.mockResolvedValueOnce(reply(200, []));
    finish(reply(401, {}));
    await expect(pending).resolves.toEqual([]);
    expect(authorization(1)).toBe(`Bearer ${next}`);
  });

  it("retries only once and reports a 401 for the new token", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    const expire = vi.fn();
    const unsubscribe = watchSessionUnauthorized(expire);
    try {
      const finish = held();
      const pending = api.listDatasets();
      const settle = beginTokenRotation(old);
      storeToken(next);
      settle(next);
      fetchMock.mockResolvedValueOnce(reply(401, {}));
      finish(reply(401, {}));
      await expect(pending).rejects.toMatchObject({ status: 401 });
      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(expire).toHaveBeenCalledExactlyOnceWith(next);
    } finally {
      unsubscribe();
    }
  });

  it("fails the request when the refresh fails, leaving sign-out to the refresh's owner", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    const expire = vi.fn();
    const unsubscribe = watchSessionUnauthorized(expire);
    try {
      const settle = beginTokenRotation(old);
      fetchMock.mockResolvedValueOnce(reply(401, {}));
      const pending = api.listDatasets();
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      settle(null);
      await expect(pending).rejects.toMatchObject({ status: 401 });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(expire).not.toHaveBeenCalled();
    } finally {
      unsubscribe();
    }
  });

  it("asks the session to recover once and replays every rejected request after the refresh", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    let settle: ((to: string | null) => void) | undefined;
    const recover = vi.fn(() => { settle = beginTokenRotation(old); });
    const unsubscribe = watchSessionUnauthorized(recover);
    try {
      fetchMock.mockImplementation(async (_path, init) => {
        const bearer = new Headers(init?.headers).get("Authorization");
        return bearer === `Bearer ${next}` ? reply(200, []) : reply(401, {});
      });
      const first = api.listDatasets();
      const second = fetchMedia(candidateClipUrl(3), new AbortController().signal);
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
      await Promise.resolve();
      expect(recover).toHaveBeenCalledExactlyOnceWith(old);
      storeToken(next);
      settle?.(next);
      await expect(first).resolves.toEqual([]);
      await expect(second).resolves.toBeInstanceOf(Blob);
      expect(fetchMock).toHaveBeenCalledTimes(4);
      expect(recover).toHaveBeenCalledTimes(1);
    } finally {
      unsubscribe();
    }
  });

  it("still fails a rejected request when nobody refreshes the session", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    const expire = vi.fn();
    const unsubscribe = watchSessionUnauthorized(expire);
    try {
      fetchMock.mockResolvedValueOnce(reply(401, {}));
      await expect(api.listDatasets()).rejects.toMatchObject({ status: 401 });
      expect(expire).toHaveBeenCalledExactlyOnceWith(old);
      expect(fetchMock).toHaveBeenCalledTimes(1);
    } finally {
      unsubscribe();
    }
  });

  it("never adopts a token that is not the rotation's successor", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    const finish = held();
    const pending = api.listDatasets();
    const settle = beginTokenRotation(old);
    storeToken(`other-${old}`);
    settle(next);
    finish(reply(401, {}));
    await expect(pending).rejects.toMatchObject({ status: 401 });
    await expect(api.listDatasets()).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("stops waiting when the page aborts the request", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    beginTokenRotation(old);
    fetchMock.mockResolvedValueOnce(reply(401, {}));
    const controller = new AbortController();
    const pending = api.listDatasets(controller.signal);
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("sends protected media again with the new token", async () => {
    storeToken(old);
    setWorkspaceSession(old);
    const finish = held();
    const pending = fetchMedia(candidateClipUrl(2), new AbortController().signal);
    const settle = beginTokenRotation(old);
    storeToken(next);
    settle(next);
    fetchMock.mockResolvedValueOnce(new Response("clip"));
    finish(reply(401, {}));
    expect(await (await pending).text()).toBe("clip");
    expect(authorization(1)).toBe(`Bearer ${next}`);
  });
});
