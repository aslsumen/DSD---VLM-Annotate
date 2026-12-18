import { describe, expect, it } from "vitest";

import {
  SESSION_ENDED,
  SESSION_INACTIVITY_EXPIRED,
  SESSION_INACTIVITY_NOTICE,
  sessionEndedNotice,
} from "./sessionLifecycle";

describe("session inactivity notice", () => {
  it("explains a 2-hour inactivity sign-out in readable language", () => {
    expect(SESSION_INACTIVITY_NOTICE).toBe(
      "You were signed out after 2 hours of inactivity. Sign in again to continue.",
    );
    expect(sessionEndedNotice(SESSION_INACTIVITY_EXPIRED)).toBe(SESSION_INACTIVITY_NOTICE);
  });

  it("keeps the generic notice for ordinary session expiry", () => {
    expect(sessionEndedNotice("INVALID_SESSION")).toBe(SESSION_ENDED);
    expect(sessionEndedNotice(undefined)).toBe(SESSION_ENDED);
  });
});
