/** Account-link helpers shared by the admin reset dialog and reset page. */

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
