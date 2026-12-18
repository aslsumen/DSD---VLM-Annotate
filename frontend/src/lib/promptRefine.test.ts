import { describe, expect, it } from "vitest";

import { buildRefinePayload, REFINE_TIMEOUT_MS, refineTimeoutError } from "./promptRefine";

describe("one-click prompt refinement payload", () => {
  it("uses the built-in rewrite by default (no meta-prompt required)", () => {
    expect(buildRefinePayload("  A person opens a door.  ", "")).toEqual({
      prompt: "A person opens a door.",
    });
    expect(buildRefinePayload("A person opens a door.", "   ")).toEqual({
      prompt: "A person opens a door.",
    });
  });

  it("sends a trimmed custom rewrite instruction only when supplied", () => {
    expect(buildRefinePayload("Una persona abre una puerta.", "  Keep Spanish; name the object. ")).toEqual({
      prompt: "Una persona abre una puerta.",
      instructions: "Keep Spanish; name the object.",
    });
  });

  it("has a bounded UI wait with a readable timeout error", () => {
    expect(REFINE_TIMEOUT_MS).toBeGreaterThan(0);
    expect(REFINE_TIMEOUT_MS).toBeLessThanOrEqual(60_000);
    expect(refineTimeoutError()).toMatchObject({ status: 504, code: "GEMINI_TIMEOUT" });
    expect(refineTimeoutError().message).toContain("prompt is unchanged");
  });
});
