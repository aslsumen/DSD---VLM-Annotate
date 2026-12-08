/** Rules of dataset membership and invitations, mirroring the API restrictions. */
import type { DatasetMember, User, UserRole } from "../types";
import type { ApiError } from "./api";

/** Dataset Administrators may only invite Annotators (`POST /auth/invitations`). */
export function invitableRoles(viewer: UserRole | null): UserRole[] {
  return viewer === "administrator" ? ["annotator", "dataset_admin", "administrator"] : ["annotator"];
}

export function invitationLink(location: { origin: string; pathname: string }, token: string): string {
  return `${location.origin}${location.pathname}#/invite/${encodeURIComponent(token)}`;
}

/** Administrators open every dataset; the other roles have to be added to one. */
export function needsMembership(role: UserRole): boolean {
  return role !== "administrator";
}

/** Accounts worth suggesting to an Administrator: active, not yet members, and in need of it. */
export function assignableUsers(users: User[], members: DatasetMember[]): User[] {
  const assigned = new Set(members.map((member) => member.user_id));
  return users
    .filter((user) => user.is_active && needsMembership(user.role) && !assigned.has(user.id))
    .sort((a, b) => a.full_name.localeCompare(b.full_name) || a.email.localeCompare(b.email));
}

export function memberErrorMessage(error: ApiError, email: string): string {
  switch (error.code) {
    case "USER_NOT_FOUND":
      return `No account uses ${email}. Invite this person, then add them once they have created their account.`;
    case "MEMBER_EXISTS":
      return `${email} is already a member of this dataset.`;
    case "INVALID_EMAIL":
    case "VALIDATION_ERROR":
      return "Enter a valid email address.";
    case "FORBIDDEN":
      return "Dataset Administrators can only add Annotators.";
    default:
      return error.message;
  }
}
