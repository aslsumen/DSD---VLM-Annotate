import { describe, expect, it } from "vitest";

import { newPasswordError, PASSWORD_MIN_LENGTH, passwordResetLink } from "./account";

describe("password reset account helpers", () => {
  it("builds the hash reset link in the invitation-link pattern", () => {
    expect(passwordResetLink({ origin: "http://127.0.0.1:8000", pathname: "/" }, "abc_DEF-123")).toBe(
      "http://127.0.0.1:8000/#/reset-password/abc_DEF-123",
    );
  });

  it("requires a new password of at least 8 characters confirmed twice", () => {
    expect(PASSWORD_MIN_LENGTH).toBe(8);
    expect(newPasswordError("short7!", "short7!")).toContain("at least 8");
    expect(newPasswordError("longenough", "different!")).toBe("The two passwords are different.");
    expect(newPasswordError("longenough", "longenough")).toBeNull();
  });
});
