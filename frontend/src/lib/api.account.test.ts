import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, storeToken, watchSessionUnauthorized } from "./api";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  const storage = new Map<string, string>();
  vi.stubGlobal("window", {
    location: { origin: "https://workspace.example", pathname: "/" },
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

describe("inactive session signalling", () => {
  it("forwards the dedicated inactivity code so the UI can show the 2-hour notice", async () => {
    storeToken("tok-idle");
    const expired = vi.fn();
    const stop = watchSessionUnauthorized(expired);
    try {
      fetchMock.mockResolvedValueOnce(
        Response.json(
          { code: "SESSION_INACTIVITY_EXPIRED", message: "You were signed out after 2 hours of inactivity." },
          { status: 401 },
        ),
      );
      await expect(api.listUsers()).rejects.toMatchObject({
        status: 401,
        code: "SESSION_INACTIVITY_EXPIRED",
      });
      expect(expired).toHaveBeenCalledWith(
        "tok-idle", "SESSION_INACTIVITY_EXPIRED", "You were signed out after 2 hours of inactivity.",
      );
    } finally {
      stop();
    }
  });

  it("keeps the ordinary one-argument callback for other 401s", async () => {
    storeToken("tok-expired");
    const expired = vi.fn();
    const stop = watchSessionUnauthorized(expired);
    try {
      fetchMock.mockResolvedValueOnce(
        Response.json({ code: "INVALID_SESSION", message: "gone" }, { status: 401 }),
      );
      await expect(api.listUsers()).rejects.toMatchObject({ code: "INVALID_SESSION" });
      expect(expired).toHaveBeenCalledWith("tok-expired");
    } finally {
      stop();
    }
  });
});

describe("password reset API methods", () => {
  it("creates an administrator reset link for a user id with the bearer token", async () => {
    storeToken("tok-admin");
    const link = {
      id: 9,
      user_id: 7,
      email: "ana@example.com",
      expires_at: "2026-12-18T17:30:00Z",
      token: "reset-token-1234567890abcdef",
    };
    fetchMock.mockResolvedValueOnce(Response.json(link, { status: 201 }));
    await expect(api.createPasswordResetLink(7)).resolves.toEqual(link);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/auth/password-reset/links");
    const init = fetchMock.mock.calls[0]?.[1];
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ user_id: 7 });
    expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer tok-admin");
  });

  it("confirms a reset anonymously with the token and new password", async () => {
    fetchMock.mockResolvedValueOnce(Response.json({ detail: "password updated" }));
    await expect(api.confirmPasswordReset("reset-token", "new-password-2")).resolves.toBeUndefined();
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/auth/password-reset/confirm");
    const init = fetchMock.mock.calls[0]?.[1];
    expect(JSON.parse(String(init?.body))).toEqual({
      token: "reset-token",
      new_password: "new-password-2",
    });
    expect(new Headers(init?.headers).get("Authorization")).toBeNull();
  });

  it("reads the public health capabilities without the stored session token", async () => {
    storeToken("tok-stale");
    fetchMock.mockResolvedValueOnce(Response.json({
      status: "ok", app: "VLM Annotate", version: "1", environment: "test", database: "sqlite",
      adapter: "mock", email_delivery: true,
    }));
    await expect(api.getPublicHealth()).resolves.toMatchObject({ email_delivery: true });
    const init = fetchMock.mock.calls[0]?.[1];
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/health");
    expect(new Headers(init?.headers).get("Authorization")).toBeNull();
    expect(init?.credentials).toBe("omit");
  });
});
