import { describe, expect, it } from "vitest";

import { VERIFIER_DOC_PATH, VERIFIER_NOTE_SHORT, VERIFIER_NOTE_TITLE } from "./verifier";

describe("Verifier architectural placeholder", () => {
  it("is an honest read-only future-work note, not a role/UI claim", () => {
    expect(VERIFIER_NOTE_TITLE).toContain("future Verifier");
    expect(VERIFIER_NOTE_TITLE).toContain("extension point");
    expect(VERIFIER_NOTE_SHORT).toContain("latest saved verdict");
    expect(VERIFIER_NOTE_SHORT).toContain("reviewed_at");
    expect(VERIFIER_NOTE_SHORT).toContain("no verifier UI or workflow is part of the MVP");
    expect(VERIFIER_NOTE_SHORT).toContain("future Verifier adjudication role");
    expect(VERIFIER_DOC_PATH).toBe("docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md");
  });
});
