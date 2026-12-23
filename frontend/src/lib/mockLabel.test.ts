import { describe, expect, it } from "vitest";

import { adapterDisplayName, adapterOptionLabel, isMockAdapter, MOCK_ADAPTER_LABEL } from "./mockLabel";

describe("mock adapter labelling", () => {
  it("uses the clean Mock (test) label", () => {
    expect(MOCK_ADAPTER_LABEL).toBe("Mock (test)");
    expect(adapterOptionLabel("mock", "1.0.0")).toBe("Mock (test)");
    expect(isMockAdapter("mock")).toBe(true);
    expect(isMockAdapter("gemini")).toBe(false);
  });

  it("keeps real adapters labelled cleanly without duplicated prefixes", () => {
    expect(adapterOptionLabel("videojev", "videojev-4b-0.1.0")).toBe(
      "VideoJev-4B \u00b7 0.1.0",
    );
    expect(adapterOptionLabel("videojev", "videojev-4b-unavailable")).toBe("VideoJev-4B");
    expect(adapterOptionLabel("gemini", "gemini-gemini-3.5-flash-lite")).toBe(
      "Gemini \u00b7 gemini-3.5-flash-lite",
    );
    expect(adapterOptionLabel("gemini", "")).toBe("Gemini");
  });

  it("formats short display names for status readouts and tables", () => {
    expect(adapterDisplayName("mock")).toBe("Mock (test)");
    expect(adapterDisplayName("videojev")).toBe("VideoJev-4B");
    expect(adapterDisplayName("gemini")).toBe("Gemini");
    expect(adapterDisplayName("custom-model")).toBe("custom-model");
    expect(adapterDisplayName(null)).toBe("—");
    expect(adapterDisplayName(undefined)).toBe("—");
  });
});
