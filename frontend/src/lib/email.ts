/** Texts of the Administrator Email page (`#/email`). */
import type { ApiError } from "./api";
import type { EmailIssue, EmailService } from "../types";

const SECURITY_LABEL: Record<NonNullable<EmailService["smtp"]>["security"], string> = {
  starttls: "STARTTLS",
  ssl: "SSL/TLS",
  none: "None (unencrypted)",
};

/** How this server delivers email, in a few words. */
export function emailBackendLabel(service: Pick<EmailService, "backend" | "custom_backend">): string {
  switch (service.backend) {
    case "smtp":
      return "SMTP mail server";
    case "console":
      return "Worker log only (development, nothing is sent)";
    case "custom":
      return `Custom sender (${service.custom_backend ?? "unknown"})`;
    default:
      return "Off";
  }
}

export function smtpSecurityLabel(security: NonNullable<EmailService["smtp"]>["security"]): string {
  return SECURITY_LABEL[security];
}

export function emailKindLabel(kind: string): string {
  if (kind === "invitation") return "Invitation";
  if (kind === "password_reset") return "Password reset";
  if (kind === "test") return "Test email";
  return kind;
}

function attempts(count: number): string {
  return `${count} ${count === 1 ? "attempt" : "attempts"}`;
}

/** What happens next to an email that failed. `format` renders the retry time. */
export function emailIssueStatus(issue: EmailIssue, format: (value: string) => string): string {
  if (issue.status === "failed") return `Given up after ${attempts(issue.attempts)}`;
  if (issue.status === "sending") return `Sending again (attempt ${issue.attempts})`;
  return issue.next_attempt_at
    ? `Failed ${attempts(issue.attempts)}, next try ${format(issue.next_attempt_at)}`
    : `Failed ${attempts(issue.attempts)}, waiting`;
}

export function clearFailedLabel(count: number): string {
  return `Clear ${count} given-up ${count === 1 ? "email" : "emails"}`;
}

export function clearedMessage(removed: number): string {
  if (removed === 0) return "There were no given-up emails to clear.";
  return `Cleared ${removed} given-up ${removed === 1 ? "email" : "emails"}.`;
}

/** Why the test email was not sent, in words an Administrator can act on. */
export function testEmailErrorMessage(error: ApiError): string {
  switch (error.code) {
    case "EMAIL_TEST_FAILED":
      return `The mail server did not accept the email. Its answer: ${error.message}`;
    case "EMAIL_DISABLED":
      return "Email is off on this server, so no test email can be sent.";
    case "INVALID_EMAIL":
    case "VALIDATION_ERROR":
      return "Enter a valid email address.";
    case "RATE_LIMITED":
      return "Too many test emails in a short time. Wait a moment and try again.";
    default:
      return error.message;
  }
}
