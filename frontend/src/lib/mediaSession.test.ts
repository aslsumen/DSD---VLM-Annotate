import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ensureMediaSession, probeMedia, storeToken, watchSessionUnauthorized } from "./api";

const fetchMock = vi.fn<typeof fetch>();
const noContent = () => new Response(null, { status: 204 });
const mints = () => fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/auth/media-session"));
const header = (call: number, name: string) => new Headers(fetchMock.mock.calls[call]?.[1]?.headers).get(name);

beforeEach(() => {
  const storage = new Map<string, string>();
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
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

// Each test uses its own token: the memo is module state keyed by token.
describe("ensureMediaSession", () => {
  it("does nothing without a stored token (development mode)", async () => {
    await ensureMediaSession();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("mints the cookie once per token, with the bearer header", async () => {
    storeToken("tok-memo");
    fetchMock.mockResolvedValue(noContent());
    await Promise.all([ensureMediaSession(), ensureMediaSession()]);
    await ensureMediaSession();
    expect(mints()).toHaveLength(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/auth/media-session");
    expect(fetchMock.mock.calls[0]?.[1]?.method).toBe("POST");
    expect(fetchMock.mock.calls[0]?.[1]?.credentials).toBe("same-origin");
    expect(header(0, "Authorization")).toBe("Bearer tok-memo");
  });

  it("mints again for another token (login as another user)", async () => {
    fetchMock.mockResolvedValue(noContent());
    storeToken("tok-a");
    await ensureMediaSession();
    storeToken("tok-b");
    await ensureMediaSession();
    await ensureMediaSession();
    expect(mints()).toHaveLength(2);
    expect(header(1, "Authorization")).toBe("Bearer tok-b");
  });

  it("resets on logout and when forced", async () => {
    fetchMock.mockResolvedValue(noContent());
    storeToken("tok-reset");
    await ensureMediaSession();
    await api.logout("tok-reset");
    await ensureMediaSession();
    await ensureMediaSession(true);
    expect(mints()).toHaveLength(3);
  });

  it("does not cache a failure and reports an ended session", async () => {
    storeToken("tok-fail");
    const expired = vi.fn();
    const stop = watchSessionUnauthorized(expired);
    try {
      fetchMock
        .mockResolvedValueOnce(Response.json({ code: "INVALID_SESSION", message: "gone" }, { status: 401 }))
        .mockResolvedValueOnce(noContent());
      await expect(ensureMediaSession()).rejects.toMatchObject({ status: 401, code: "INVALID_SESSION" });
      expect(expired).toHaveBeenCalledWith("tok-fail");
      await ensureMediaSession();
      expect(mints()).toHaveLength(2);
    } finally {
      stop();
    }
  });
});

describe("probeMedia", () => {
  const signal = () => new AbortController().signal;

  it("asks for the first byte with the bearer header and reports a healthy server as null", async () => {
    storeToken("tok-probe");
    fetchMock.mockResolvedValueOnce(new Response("x", { status: 206 }));
    await expect(probeMedia("/api/v1/videos/1/stream", signal())).resolves.toBeNull();
    expect(header(0, "Range")).toBe("bytes=0-0");
    expect(header(0, "Authorization")).toBe("Bearer tok-probe");
  });

  it("returns the server's JSON error", async () => {
    storeToken("tok-probe-404");
    fetchMock.mockResolvedValueOnce(
      Response.json({ code: "CLIP_NOT_AVAILABLE", message: "no clip" }, { status: 404 }),
    );
    await expect(probeMedia("/api/v1/candidates/1/clip", signal())).resolves.toMatchObject({
      status: 404, code: "CLIP_NOT_AVAILABLE",
    });
  });

  it("reports a 401 to the session layer", async () => {
    storeToken("tok-probe-401");
    const expired = vi.fn();
    const stop = watchSessionUnauthorized(expired);
    try {
      fetchMock.mockResolvedValueOnce(Response.json({ code: "INVALID_SESSION", message: "gone" }, { status: 401 }));
      await expect(probeMedia("/api/v1/videos/1/stream", signal())).resolves.toMatchObject({ status: 401 });
      expect(expired).toHaveBeenCalledWith("tok-probe-401");
    } finally {
      stop();
    }
  });

  it.each([
    "https://other.example/api/v1/videos/1/stream", "/api/v1/auth/users",
    "/api/v1/candidates/1/thumbnail", "/api/v1/exports/1/download",
  ])("refuses %s before sending the bearer token", async path => {
    storeToken("tok-probe-bad");
    await expect(probeMedia(path, signal())).rejects.toMatchObject({ code: "INVALID_MEDIA_URL" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("sends no Authorization header in development mode", async () => {
    fetchMock.mockResolvedValueOnce(new Response("x", { status: 206 }));
    await probeMedia("/api/v1/videos/1/stream", signal());
    expect(header(0, "Authorization")).toBeNull();
  });
});
