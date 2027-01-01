import { describe, expect, it } from "vitest";

import { VERIFIER_DOC_PATH, VERIFIER_NOTE_SHORT, VERIFIER_NOTE_TITLE } from "./verifier";

describe("Review consolidation note", () => {
  it("explains export consolidation without internal database terms or role claims", () => {
    expect(VERIFIER_NOTE_TITLE).toBe("How review decisions are exported");
    expect(VERIFIER_NOTE_SHORT).toBe(
      "Each candidate is exported once, with its latest saved decision. If several people reviewed it, only the most recent decision is exported.",
    );
    expect(VERIFIER_NOTE_SHORT).not.toContain("reviewed_at");
    expect(VERIFIER_NOTE_SHORT).not.toContain("annotation id");
    expect(VERIFIER_DOC_PATH).toBe("docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md");
  });
});
