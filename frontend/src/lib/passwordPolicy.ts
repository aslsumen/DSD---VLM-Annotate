/** The API's password rules (backend `auth.py`), checked before sending a new password. */
export const PASSWORD_MIN_LENGTH = 8;
export const PASSWORD_MAX_LENGTH = 200;

/**
 * Length as the API counts it: Unicode code points (Python `len`), not UTF-16 code units,
 * so an emoji counts as one character, not two.
 */
export function passwordLength(password: string): number {
  return [...password].length;
}

/** Checks a new password and its confirmation; returns the message to show, or "". */
export function newPasswordProblem(password: string, confirm: string): string {
  const length = passwordLength(password);
  if (length < PASSWORD_MIN_LENGTH) {
    return `The password must have at least ${PASSWORD_MIN_LENGTH} characters.`;
  }
  if (length > PASSWORD_MAX_LENGTH) {
    return `The password must have at most ${PASSWORD_MAX_LENGTH} characters.`;
  }
  if (password !== confirm) return "The two passwords are different.";
  return "";
}

/** The message for the API's own password refusals, in the same words as the client checks. */
export function passwordPolicyMessage(code: string, fallback: string): string {
  if (code === "PASSWORD_TOO_SHORT") return `The password must have at least ${PASSWORD_MIN_LENGTH} characters.`;
  if (code === "PASSWORD_TOO_LONG") return `The password must have at most ${PASSWORD_MAX_LENGTH} characters.`;
  return fallback;
}
