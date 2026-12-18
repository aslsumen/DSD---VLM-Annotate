import { describe, expect, it } from "vitest";

import { adapterOptionLabel, isMockAdapter, MOCK_ADAPTER_LABEL } from "./mockLabel";

describe("mock adapter labelling", () => {
  it("uses the explicit synthetic/not-real-AI label", () => {
    expect(MOCK_ADAPTER_LABEL).toBe(
      "Mock adapter (random synthetic intervals for UI/workflow testing \u2014 not real AI detection)",
    );
    expect(adapterOptionLabel("mock", "1.0.0")).toBe(MOCK_ADAPTER_LABEL);
    expect(isMockAdapter("mock")).toBe(true);
    expect(isMockAdapter("gemini")).toBe(false);
  });

  it("keeps real adapters labelled with their version", () => {
    expect(adapterOptionLabel("videojev", "videojev-4b-0.1.0")).toBe(
      "videojev \u00b7 videojev-4b-0.1.0",
    );
    expect(adapterOptionLabel("gemini", "")).toBe("gemini");
  });
});
