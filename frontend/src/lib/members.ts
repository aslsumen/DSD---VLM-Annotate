/** Rules of dataset membership and invitations, mirroring the API restrictions. */
import type { DatasetMember, InvitationCreated, User, UserRole } from "../types";
import type { ApiError } from "./api";

/**
 * Roles the viewer may invite (`POST /auth/invitations`): Dataset Administrators
 * invite Annotators and Dataset Administrators; only Administrators invite Administrators.
 */
export function invitableRoles(viewer: UserRole | null): UserRole[] {
  if (viewer === "administrator") return ["annotator", "dataset_admin", "administrator"];
  if (viewer === "dataset_admin") return ["annotator", "dataset_admin"];
  return ["annotator"];
}

export function invitationLink(location: { origin: string; pathname: string }, token: string): string {
  return `${location.origin}${location.pathname}#/invite/${encodeURIComponent(token)}`;
}

/** Whether the server queued the invitation email, so the shown link is only a fallback. */
export function invitationEmailQueued(invitation: Pick<InvitationCreated, "email_delivery">): boolean {
  return invitation.email_delivery === "queued";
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

/**
 * Whether the viewer may remove this member (`DELETE /datasets/{id}/members/{user_id}`):
 * Administrators remove anyone; Dataset Administrators only Annotators, never themselves.
 */
export function canRemoveMember(
  viewer: { role: UserRole | null; userId: number | null },
  member: Pick<DatasetMember, "user_id" | "role">,
): boolean {
  if (viewer.role === "administrator") return true;
  return viewer.role === "dataset_admin" && member.role === "annotator" && member.user_id !== viewer.userId;
}

export function removeMemberErrorMessage(error: ApiError, name: string): string {
  switch (error.code) {
    case "MEMBER_NOT_FOUND":
      return `${name} is no longer a member of this dataset.`;
    case "FORBIDDEN":
      return "Dataset Administrators can only remove Annotators, and not themselves.";
    default:
      return error.message;
  }
}

export function memberErrorMessage(error: ApiError, email: string): string {
  switch (error.code) {
    case "USER_NOT_FOUND":
      return `No account uses ${email}. Invite this person, then add them once they have created their account.`;
    case "ACCOUNT_DISABLED":
      return `${email} is deactivated. An Administrator must reactivate the account before it can be added.`;
    case "MEMBER_EXISTS":
      return `${email} is already a member of this dataset.`;
    case "INVALID_EMAIL":
    case "VALIDATION_ERROR":
      return "Enter a valid email address.";
    case "FORBIDDEN":
      return "Dataset Administrators cannot add Administrators, who open every dataset anyway.";
    default:
      return error.message;
  }
}
