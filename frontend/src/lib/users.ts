/** Rules of the Users page account actions (USR-7), mirroring `PATCH /auth/users/{id}`. */
import type { User, UserRole } from "../types";
import type { ApiError } from "./api";
import { ROLE_LABEL } from "./search";

export const ASSIGNABLE_ROLES: UserRole[] = ["annotator", "dataset_admin", "administrator"];

/**
 * Why the viewer cannot change this account, or null when they can. Only
 * Administrators manage accounts, and never their own: another Administrator has
 * to, so that nobody demotes or locks out the last one by mistake.
 */
export function accountChangeBlocked(
  viewer: { role: UserRole | null; userId: number | null },
  user: Pick<User, "id">,
): string | null {
  if (viewer.role !== "administrator") return "Only Administrators manage accounts.";
  if (viewer.userId === user.id) return "Another Administrator has to change your own account.";
  return null;
}

/**
 * Why the viewer cannot deactivate or reactivate this account, or null when they
 * can. Administrators manage every other account; Dataset Administrators only
 * Annotator accounts, and never change a role.
 */
export function activationBlocked(
  viewer: { role: UserRole | null; userId: number | null },
  user: Pick<User, "id" | "role">,
): string | null {
  if (viewer.role === "dataset_admin") {
    return user.role === "annotator" ? null : "Only Administrators deactivate this account.";
  }
  return accountChangeBlocked(viewer, user);
}

/** What a role change does, shown before it is saved. */
export function roleChangeSummary(user: Pick<User, "full_name" | "email" | "role">, role: UserRole): string {
  const name = user.full_name || user.email;
  if (role === user.role) return `${name} is already ${article(role)} ${ROLE_LABEL[role]}.`;
  const access =
    role === "administrator"
      ? "They will open every dataset and manage accounts."
      : "They keep the datasets they are a member of.";
  return `${name} becomes ${article(role)} ${ROLE_LABEL[role]} on their next action. ${access}`;
}

function article(role: UserRole): string {
  return role === "annotator" || role === "administrator" ? "an" : "a";
}

export function userUpdateErrorMessage(error: ApiError): string {
  switch (error.code) {
    case "CANNOT_CHANGE_OWN_ACCOUNT":
      return "You cannot change your own role or deactivate yourself. Ask another Administrator.";
    case "LAST_ADMINISTRATOR":
      return "At least one active Administrator must remain.";
    case "USER_NOT_FOUND":
      return "This account no longer exists. Reload the list.";
    default:
      return error.message;
  }
}

/**
 * Who may open the account list (`GET /auth/users`): Administrators see every
 * account, Dataset Administrators their level and below; Annotators see none.
 */
export function canListUsers(viewer: UserRole | null): boolean {
  return viewer === "administrator" || viewer === "dataset_admin";
}
