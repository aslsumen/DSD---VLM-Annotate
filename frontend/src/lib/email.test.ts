import { describe, expect, it } from "vitest";

import { ApiError } from "./api";
import {
  clearFailedLabel,
  clearedMessage,
  emailBackendLabel,
  emailIssueStatus,
  emailKindLabel,
  smtpSecurityLabel,
  testEmailErrorMessage,
  testEmailSuccess,
} from "./email";
import type { EmailIssue } from "../types";

const issue = (overrides: Partial<EmailIssue>): EmailIssue => ({
  id: 1,
  kind: "invitation",
  recipient: "person@example.com",
  status: "pending",
  attempts: 1,
  last_error: "OSError: connection refused",
  updated_at: "2026-12-22T10:00:00+00:00",
  next_attempt_at: "2026-12-22T10:00:30+00:00",
  ...overrides,
});

describe("emailBackendLabel", () => {
  it("names each delivery mode", () => {
    expect(emailBackendLabel({ backend: "disabled", custom_backend: null })).toBe("Off");
    expect(emailBackendLabel({ backend: "smtp", custom_backend: null })).toBe("SMTP mail server");
    expect(emailBackendLabel({ backend: "console", custom_backend: null })).toContain("nothing is sent");
    expect(emailBackendLabel({ backend: "custom", custom_backend: "acme.mail:Sender" })).toBe(
      "Custom sender (acme.mail:Sender)",
    );
  });

  it("labels SMTP security and email kinds", () => {
    expect(smtpSecurityLabel("starttls")).toBe("STARTTLS");
    expect(smtpSecurityLabel("none")).toContain("unencrypted");
    expect(emailKindLabel("password_reset")).toBe("Password reset");
    expect(emailKindLabel("newsletter")).toBe("newsletter");
  });
});

describe("emailIssueStatus", () => {
  const format = (value: string) => `<${value}>`;

  it("says when a failed email is tried again", () => {
    expect(emailIssueStatus(issue({ attempts: 2 }), format)).toBe(
      "Failed 2 attempts, next try <2026-12-22T10:00:30+00:00>",
    );
    expect(emailIssueStatus(issue({ next_attempt_at: null }), format)).toBe("Failed 1 attempt, waiting");
  });

  it("separates given-up and in-flight emails", () => {
    expect(emailIssueStatus(issue({ status: "failed", attempts: 6, next_attempt_at: null }), format)).toBe(
      "Given up after 6 attempts",
    );
    expect(emailIssueStatus(issue({ status: "sending", attempts: 3 }), format)).toBe("Sending again (attempt 3)");
  });
});

describe("clearing given-up emails", () => {
  it("counts in words", () => {
    expect(clearFailedLabel(1)).toBe("Clear 1 given-up email");
    expect(clearFailedLabel(3)).toBe("Clear 3 given-up emails");
    expect(clearedMessage(0)).toBe("There were no given-up emails to clear.");
    expect(clearedMessage(2)).toBe("Cleared 2 given-up emails.");
  });
});

describe("test email feedback", () => {
  it("distinguishes local logging, SMTP acceptance and custom senders", () => {
    const to = "ops@example.com";
    expect(testEmailSuccess("console", to)).toBe("Test email written to the API log. No email was sent.");
    expect(testEmailSuccess("smtp", to)).toContain("mail server accepted the email for " + to);
    expect(testEmailSuccess("custom", to)).toContain("configured sender accepted");
  });

  it("uses the delivery diagnostic without assuming an SMTP rejection", () => {
    const message = "SMTPAuthenticationError: authentication failed (SMTP 535)";
    expect(testEmailErrorMessage(new ApiError(502, "EMAIL_TEST_FAILED", message))).toBe(message);
  });

  it("explains the other refusals", () => {
    expect(testEmailErrorMessage(new ApiError(409, "EMAIL_DISABLED", "x"))).toContain("Email is off");
    expect(testEmailErrorMessage(new ApiError(422, "INVALID_EMAIL", "x"))).toBe("Enter a valid email address.");
    expect(testEmailErrorMessage(new ApiError(429, "RATE_LIMITED", "x"))).toContain("Too many test emails");
    expect(testEmailErrorMessage(new ApiError(500, "INTERNAL_ERROR", "Server failed"))).toBe("Server failed");
  });
});
