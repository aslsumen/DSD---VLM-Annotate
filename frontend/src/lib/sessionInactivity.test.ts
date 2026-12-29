import { describe, expect, it } from "vitest";

import {
  SESSION_ENDED,
  SESSION_INACTIVITY_EXPIRED,
  SESSION_INACTIVITY_NOTICE,
  sessionEndedNotice,
} from "./sessionLifecycle";

describe("session inactivity notice", () => {
  it("uses the configured timeout notice, with a generic fallback", () => {
    expect(SESSION_INACTIVITY_NOTICE).toBe(
      "You were signed out due to inactivity. Sign in again to continue.",
    );
    expect(sessionEndedNotice(SESSION_INACTIVITY_EXPIRED)).toBe(SESSION_INACTIVITY_NOTICE);
    expect(sessionEndedNotice(SESSION_INACTIVITY_EXPIRED, "Signed out after 15 seconds."))
      .toBe("Signed out after 15 seconds.");
  });

  it("keeps the generic notice for ordinary session expiry", () => {
    expect(sessionEndedNotice("INVALID_SESSION")).toBe(SESSION_ENDED);
    expect(sessionEndedNotice(undefined)).toBe(SESSION_ENDED);
  });
});
