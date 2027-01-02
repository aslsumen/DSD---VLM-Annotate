import { afterEach, describe, expect, it, vi } from "vitest";

import type { DatasetMember, User, UserRole } from "../types";
import { api, ApiError, setWorkspaceSession } from "./api";
import {
  assignableUsers,
  canRemoveMember,
  invitableRoles,
  invitationEmailQueued,
  invitationLink,
  memberErrorMessage,
  needsMembership,
  removeMemberErrorMessage,
} from "./members";

const user = (id: number, role: UserRole, full_name: string, is_active = true): User => ({
  id, role, full_name, is_active, email: `u${id}@example.test`, created_at: "2026-12-07T00:00:00Z",
});
const member = (user_id: number): DatasetMember => ({
  user_id, email: `u${user_id}@example.test`, full_name: "Member", role: "annotator",
  created_at: "2026-12-07T00:00:00Z",
});

describe("invitableRoles", () => {
  it("lets an administrator invite every role", () => {
    expect(invitableRoles("administrator")).toEqual(["annotator", "dataset_admin", "administrator"]);
  });

  it("lets a Dataset Administrator invite Annotators and Dataset Administrators, not Administrators", () => {
    expect(invitableRoles("dataset_admin")).toEqual(["annotator", "dataset_admin"]);
  });

  it.each(["annotator", null] as const)("limits %s to annotators", (role) => {
    expect(invitableRoles(role)).toEqual(["annotator"]);
  });
});

describe("invitationLink", () => {
  it("points at the acceptance page of the deployment that created it", () => {
    expect(invitationLink({ origin: "https://host.test", pathname: "/app/" }, "ab-_12"))
      .toBe("https://host.test/app/#/invite/ab-_12");
  });

  it("escapes characters that would break the route", () => {
    expect(invitationLink({ origin: "http://h", pathname: "/" }, "a/b?c")).toBe("http://h/#/invite/a%2Fb%3Fc");
  });
});

describe("assignableUsers", () => {
  const users = [
    user(1, "administrator", "Admin"),
    user(2, "annotator", "Zoe"),
    user(3, "dataset_admin", "Bea"),
    user(4, "annotator", "Gone", false),
    user(5, "annotator", "Ana"),
  ];

  it("keeps active non-administrators, sorted by name", () => {
    expect(assignableUsers(users, []).map((item) => item.id)).toEqual([5, 3, 2]);
  });

  it("drops accounts that are already members", () => {
    expect(assignableUsers(users, [member(5), member(2)]).map((item) => item.id)).toEqual([3]);
  });

  it("does not reorder the caller's list", () => {
    const copy = [...users];
    assignableUsers(users, []);
    expect(users).toEqual(copy);
  });
});

describe("memberErrorMessage", () => {
  const message = (code: string, fallback = "server text") =>
    memberErrorMessage(new ApiError(400, code, fallback), "x@example.test");

  it("explains how to proceed when the account does not exist", () => {
    expect(message("USER_NOT_FOUND")).toMatch(/No account uses x@example\.test\. Invite/);
  });

  it("covers duplicates, invalid addresses and role limits", () => {
    expect(message("ACCOUNT_DISABLED")).toContain("An Administrator must reactivate the account");
    expect(message("MEMBER_EXISTS")).toBe("x@example.test is already a member of this dataset.");
    expect(message("INVALID_EMAIL")).toBe("Enter a valid email address.");
    expect(message("VALIDATION_ERROR")).toBe("Enter a valid email address.");
    expect(message("FORBIDDEN")).toBe("Dataset Administrators cannot add Administrators, who open every dataset anyway.");
  });

  it("keeps the server message for anything else", () => {
    expect(message("DATASET_NOT_FOUND", "dataset 4 does not exist")).toBe("dataset 4 does not exist");
  });
});

describe("membership requests", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    setWorkspaceSession("");
  });

  function stubFetch(status: number, body: unknown) {
    const fetch = vi.fn(async () => new Response(JSON.stringify(body), { status }));
    vi.stubGlobal("fetch", fetch);
    return fetch;
  }

  it("lists the members of one dataset", async () => {
    const fetch = stubFetch(200, [member(2)]);
    setWorkspaceSession("");
    await expect(api.listMembers(7)).resolves.toEqual([member(2)]);
    expect(fetch).toHaveBeenCalledWith("/api/v1/datasets/7/members", expect.objectContaining({ method: "GET" }));
  });

  it("adds a member by email", async () => {
    const fetch = stubFetch(201, member(2));
    setWorkspaceSession("");
    await api.addMember(7, "u2@example.test");
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/datasets/7/members",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ email: "u2@example.test" }) }),
    );
  });

  it("removes a member by user id and accepts the empty 204 answer", async () => {
    const fetch = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetch);
    setWorkspaceSession("");
    await expect(api.removeMember(7, 2)).resolves.toBeUndefined();
    expect(fetch).toHaveBeenCalledWith("/api/v1/datasets/7/members/2", expect.objectContaining({ method: "DELETE" }));
  });

  it("surfaces the removal error code", async () => {
    stubFetch(404, { code: "MEMBER_NOT_FOUND", message: "not a member" });
    setWorkspaceSession("");
    await expect(api.removeMember(7, 2)).rejects.toMatchObject({ status: 404, code: "MEMBER_NOT_FOUND" });
  });

  it("surfaces the API error code", async () => {
    stubFetch(409, { code: "MEMBER_EXISTS", message: "already there" });
    setWorkspaceSession("");
    await expect(api.addMember(7, "u2@example.test")).rejects.toMatchObject({ status: 409, code: "MEMBER_EXISTS" });
  });
});

describe("needsMembership", () => {
  it("is false only for Administrators, who open every dataset", () => {
    expect(needsMembership("administrator")).toBe(false);
    expect(needsMembership("dataset_admin")).toBe(true);
    expect(needsMembership("annotator")).toBe(true);
  });
});

describe("canRemoveMember", () => {
  const as = (role: UserRole | null, userId: number | null = 1) => ({ role, userId });
  const target = (user_id: number, role: UserRole) => ({ user_id, role });

  it("lets an Administrator remove any member, themselves included", () => {
    for (const role of ["annotator", "dataset_admin", "administrator"] as const) {
      expect(canRemoveMember(as("administrator"), target(2, role))).toBe(true);
    }
    expect(canRemoveMember(as("administrator"), target(1, "administrator"))).toBe(true);
  });

  it("lets a Dataset Administrator remove Annotators only", () => {
    expect(canRemoveMember(as("dataset_admin"), target(2, "annotator"))).toBe(true);
    expect(canRemoveMember(as("dataset_admin"), target(2, "dataset_admin"))).toBe(false);
    expect(canRemoveMember(as("dataset_admin"), target(2, "administrator"))).toBe(false);
  });

  it("never lets a Dataset Administrator remove themselves", () => {
    expect(canRemoveMember(as("dataset_admin", 2), target(2, "dataset_admin"))).toBe(false);
    // Even if their role were reported as annotator in a stale list.
    expect(canRemoveMember(as("dataset_admin", 2), target(2, "annotator"))).toBe(false);
  });

  it.each(["annotator", null] as const)("gives %s no removal", (role) => {
    expect(canRemoveMember(as(role), target(2, "annotator"))).toBe(false);
  });
});

describe("removeMemberErrorMessage", () => {
  const error = (code: string, message = "server text") => new ApiError(400, code, message);

  it("explains a member removed elsewhere", () => {
    expect(removeMemberErrorMessage(error("MEMBER_NOT_FOUND"), "Ada")).toBe(
      "Ada is no longer a member of this dataset.");
  });

  it("explains the Dataset Administrator limit", () => {
    expect(removeMemberErrorMessage(error("FORBIDDEN"), "Ada")).toMatch(/only remove Annotators/);
  });

  it("falls back to the server message", () => {
    expect(removeMemberErrorMessage(error("HTTP_500", "Internal error"), "Ada")).toBe("Internal error");
  });
});

describe("invitationEmailQueued", () => {
  it("treats the link as a fallback only when the server queued an email", () => {
    expect(invitationEmailQueued({ email_delivery: "queued" })).toBe(true);
    expect(invitationEmailQueued({ email_delivery: "not_configured" })).toBe(false);
    expect(invitationEmailQueued({})).toBe(false);
  });
});
