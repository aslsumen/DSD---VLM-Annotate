/** Account-link helpers shared by the admin reset dialog, the reset pages and invitations. */
import type { ApiError } from "./api";

export const PASSWORD_MIN_LENGTH = 8;

/** `#/reset-password/<token>` link handed by an Administrator to the account owner. */
export function passwordResetLink(
  location: { origin: string; pathname: string },
  token: string,
): string {
  return `${location.origin}${location.pathname}#/reset-password/${encodeURIComponent(token)}`;
}

export function newPasswordError(password: string, confirmation: string): string | null {
  if (password.length < PASSWORD_MIN_LENGTH) {
    return `The password must have at least ${PASSWORD_MIN_LENGTH} characters.`;
  }
  if (password.length > 200) {
    return "The password must have at most 200 characters.";
  }
  if (password !== confirmation) {
    return "The two passwords are different.";
  }
  return null;
}

/** What the Forgot password page offers: a self-service email form, or an Administrator's link. */
export function canEmailResetLinks(emailDelivery: boolean | undefined): boolean {
  return emailDelivery === true;
}

/**
 * The reset request's error, for the Forgot password form. Success never says whether an
 * account exists (NFR-14); errors only describe the request itself.
 */
export function resetRequestErrorMessage(error: ApiError): string {
  switch (error.code) {
    case "INVALID_EMAIL":
    case "VALIDATION_ERROR":
      return "Enter a valid email address.";
    case "RATE_LIMITED":
      return "Too many requests. Wait a minute, then try again.";
    case "EMAIL_DELIVERY_UNAVAILABLE":
      return "This server does not send emails. Ask an Administrator for a reset link.";
    default:
      return error.message || "The request could not be sent. Try again.";
  }
}
