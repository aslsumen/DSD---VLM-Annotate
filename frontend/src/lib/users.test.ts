import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, setWorkspaceSession } from "./api";
import { accountChangeBlocked, activationBlocked, canListUsers, roleChangeSummary, userUpdateErrorMessage } from "./users";

describe("canListUsers", () => {
  it("lets Administrators and Dataset Administrators open the account list", () => {
    expect(canListUsers("administrator")).toBe(true);
    expect(canListUsers("dataset_admin")).toBe(true);
  });

  it.each(["annotator", null] as const)("hides it from %s", (role) => {
    expect(canListUsers(role)).toBe(false);
  });
});

describe("accountChangeBlocked", () => {
  const as = (role: "administrator" | "dataset_admin" | "annotator" | null, userId: number | null = 1) => ({
    role,
    userId,
  });

  it("lets an Administrator change another account", () => {
    expect(accountChangeBlocked(as("administrator"), { id: 2 })).toBeNull();
  });

  it("refuses an Administrator's own account", () => {
    expect(accountChangeBlocked(as("administrator", 2), { id: 2 })).toMatch(/Another Administrator/);
  });

  it.each(["dataset_admin", "annotator", null] as const)("refuses %s", (role) => {
    expect(accountChangeBlocked(as(role), { id: 2 })).toMatch(/Only Administrators/);
  });
});

describe("activationBlocked", () => {
  const as = (role: "administrator" | "dataset_admin" | "annotator" | null, userId: number | null = 1) => ({
    role,
    userId,
  });

  it("lets a Dataset Administrator deactivate an Annotator", () => {
    expect(activationBlocked(as("dataset_admin"), { id: 2, role: "annotator" })).toBeNull();
  });

  it.each(["dataset_admin", "administrator"] as const)("keeps a Dataset Administrator off %s accounts", (role) => {
    expect(activationBlocked(as("dataset_admin"), { id: 2, role })).toMatch(/Only Administrators/);
  });

  it("follows the Administrator rule for Administrators", () => {
    expect(activationBlocked(as("administrator"), { id: 2, role: "dataset_admin" })).toBeNull();
    expect(activationBlocked(as("administrator", 2), { id: 2, role: "administrator" })).toMatch(/Another Administrator/);
  });

  it.each(["annotator", null] as const)("refuses %s", (role) => {
    expect(activationBlocked(as(role), { id: 2, role: "annotator" })).toMatch(/Only Administrators/);
  });
});

describe("roleChangeSummary", () => {
  const ana = { full_name: "Ana", email: "ana@example.test", role: "annotator" as const };

  it("explains a promotion to Administrator", () => {
    expect(roleChangeSummary(ana, "administrator")).toBe(
      "Ana becomes an Administrator on their next action. They will open every dataset and manage accounts.",
    );
  });

  it("explains that memberships are kept", () => {
    expect(roleChangeSummary(ana, "dataset_admin")).toBe(
      "Ana becomes a Dataset Administrator on their next action. They keep the datasets they are a member of.",
    );
  });

  it("says when nothing changes", () => {
    expect(roleChangeSummary(ana, "annotator")).toBe("Ana is already an Annotator.");
  });
});

describe("userUpdateErrorMessage", () => {
  const error = (code: string, message = "server text") => new ApiError(409, code, message);

  it.each([
    ["CANNOT_CHANGE_OWN_ACCOUNT", /Ask another Administrator/],
    ["LAST_ADMINISTRATOR", /At least one active Administrator/],
    ["USER_NOT_FOUND", /no longer exists/],
  ])("explains %s", (code, text) => {
    expect(userUpdateErrorMessage(error(code))).toMatch(text);
  });

  it("falls back to the server message", () => {
    expect(userUpdateErrorMessage(error("HTTP_500", "Internal error"))).toBe("Internal error");
  });
});

describe("api.updateUser", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    setWorkspaceSession("");
  });

  it("sends only the requested change with PATCH", async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          id: 7, email: "ana@example.test", full_name: "Ana", role: "annotator", is_active: false,
          created_at: "2026-12-21T00:00:00Z",
        }),
        { status: 200 },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    setWorkspaceSession("");

    const user = await api.updateUser(7, { is_active: false });

    expect(user.is_active).toBe(false);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/auth/users/7",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ is_active: false }) }),
    );
  });

  it("surfaces the refusal code", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ code: "LAST_ADMINISTRATOR", message: "keep one" }), { status: 409 })));
    setWorkspaceSession("");
    await expect(api.updateUser(1, { role: "annotator" })).rejects.toMatchObject({
      status: 409, code: "LAST_ADMINISTRATOR",
    });
  });
});
