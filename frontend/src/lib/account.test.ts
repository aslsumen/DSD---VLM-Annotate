import { describe, expect, it } from "vitest";

import {
  canEmailResetLinks,
  newPasswordError,
  PASSWORD_MIN_LENGTH,
  passwordResetLink,
  resetRequestErrorMessage,
} from "./account";
import { ApiError } from "./api";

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

describe("self-service password reset", () => {
  it("offers the email form only when the server says it sends email", () => {
    expect(canEmailResetLinks(true)).toBe(true);
    expect(canEmailResetLinks(false)).toBe(false);
    // An older server does not report the capability: fall back to the Administrator link.
    expect(canEmailResetLinks(undefined)).toBe(false);
  });

  it("describes request errors without saying whether the account exists", () => {
    expect(resetRequestErrorMessage(new ApiError(422, "INVALID_EMAIL", "a valid email address is required")))
      .toBe("Enter a valid email address.");
    expect(resetRequestErrorMessage(new ApiError(429, "RATE_LIMITED", "slow down")))
      .toBe("Too many requests. Wait a minute, then try again.");
    expect(resetRequestErrorMessage(new ApiError(501, "EMAIL_DELIVERY_UNAVAILABLE", "x")))
      .toMatch(/Ask an Administrator/);
    expect(resetRequestErrorMessage(new ApiError(0, "NETWORK_ERROR", ""))).toBe(
      "The request could not be sent. Try again.",
    );
  });
});
