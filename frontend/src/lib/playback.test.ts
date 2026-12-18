import { describe, expect, it } from "vitest";

import {
  INTERVAL_END_GUARD_SECONDS,
  intervalEndTarget,
  normalisePlayScope,
  playbackStart,
} from "./playback";

const window = { start: 4, end: 9 };

describe("review playback scope", () => {
  it("defaults to the bounded selected interval and accepts full context", () => {
    expect(normalisePlayScope(null)).toBe("interval");
    expect(normalisePlayScope("interval")).toBe("interval");
    expect(normalisePlayScope("context")).toBe("context");
  });

  it("starts inside the selected interval from the beginning or when outside it", () => {
    expect(playbackStart(0, window, "interval")).toBe(4);
    expect(playbackStart(6.5, window, "interval")).toBe(6.5);
    expect(playbackStart(9, window, "interval")).toBe(4);
    // Full context lets playback continue wherever the reviewer sought.
    expect(playbackStart(0, window, "context")).toBe(0);
    expect(playbackStart(12, window, "context")).toBe(12);
  });

  it("rewinds cleanly at the end edge and never plays past end_seconds", () => {
    expect(intervalEndTarget(window.end - INTERVAL_END_GUARD_SECONDS - 0.01, window)).toBeNull();
    expect(intervalEndTarget(window.end - 0.02, window)).toBe(4);
    expect(intervalEndTarget(window.end + 0.5, window)).toBe(4);
    expect(intervalEndTarget(2, window)).toBe(4);
    // Context scope has no guard: callers only invoke this in interval mode.
    expect(intervalEndTarget(10, null)).toBeNull();
  });
});
