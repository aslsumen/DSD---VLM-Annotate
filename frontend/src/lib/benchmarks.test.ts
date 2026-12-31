import { describe, expect, it } from "vitest";

import type { BenchmarkRun } from "../types";
import {
  barWidth,
  chartRuns,
  fmtInterval,
  fmtMemory,
  fmtNumber,
  fmtPercent,
  fmtSeconds,
  fmtSigned,
  iouTone,
  modelDisplayName,
  recallTone,
  runTitle,
} from "./benchmarks";

const run = (overrides: Partial<BenchmarkRun> = {}): BenchmarkRun => ({
  id: "demo_videojev_raw_baseline",
  video: "demo_short",
  duration_seconds: 40,
  model: "VideoJev-4B",
  algorithm_mode: "baseline",
  prompt_mode: "raw",
  evidence_scope: "real GPU (WSL)",
  metrics: {},
  runtime: {},
  ...overrides,
});

describe("benchmark formatting", () => {
  it("formats numbers, percentages, seconds and signed deltas honestly", () => {
    expect(fmtNumber(0.838235)).toBe("0.838");
    expect(fmtPercent(0.857143)).toBe("85.7%");
    expect(fmtSeconds(334.9)).toBe("334.9 s");
    expect(fmtSigned(0.6896)).toBe("+0.690");
    expect(fmtSigned(-0.017)).toBe("−0.017");
    expect(fmtInterval([1, 36])).toBe("[1.0, 36.0] s");
    for (const fn of [fmtNumber, fmtPercent, fmtSeconds, fmtSigned, fmtInterval]) {
      expect(fn(null)).toBe("—");
    }
  });

  it("uses threshold tones only as visual support, never as the only signal", () => {
    expect(recallTone(1)).toBe("good");
    expect(recallTone(0.667)).toBe("warn");
    expect(recallTone(0)).toBe("bad");
    expect(recallTone(null)).toBe("neutral");
    expect(iouTone(0.838)).toBe("good");
    expect(iouTone(0.467)).toBe("warn");
    expect(iouTone(0.121)).toBe("bad");
  });

  it("clamps bar widths and keeps the CSV-facing run labels readable", () => {
    expect(barWidth(0.838)).toBe("83.8%");
    expect(barWidth(2)).toBe("100.0%");
    expect(barWidth(-1)).toBe("0.0%");
    expect(barWidth(null)).toBe("0%");
    expect(runTitle(run())).toBe("demo_short · VideoJev-4B baseline · raw");
    expect(runTitle(run({ model: "Gemini 3.5-flash-lite", algorithm_mode: "n/a (label only)", prompt_mode: "refined" }))).toBe(
      "demo_short · Gemini 3.5-flash-lite · refined",
    );
    expect(modelDisplayName("VideoJev-4B")).toContain("local GPU");
    expect(modelDisplayName("Gemini 3.5-flash-lite")).toContain("live API");
  });

  it("charts only the real demo and clip runs, not historical or overlay rows", () => {
    const runs = [
      run(),
      run({ id: "cooking_clip_gemini_raw" }),
      run({ id: "driving_clip_videojev_raw_improved" }),
      run({ id: "historical_2026_12_04" }),
    ];
    expect(chartRuns(runs).map((item) => item.id)).toEqual([
      "demo_videojev_raw_baseline",
      "cooking_clip_gemini_raw",
      "driving_clip_videojev_raw_improved",
    ]);
  });
});

it("distinguishes missing memory from a measured zero", () => {
  expect(fmtMemory(undefined)).toBe("—");
  expect(fmtMemory(null)).toBe("—");
  expect(fmtMemory(0)).toBe("0.0 MiB");
  expect(fmtMemory(7556.76)).toBe("7556.8 MiB");
});

it.each([undefined, NaN, Infinity, -Infinity, -1])("hides invalid time and memory measurements (%s)", (value) => {
  expect(fmtMemory(value)).toBe("—");
  expect(fmtSeconds(value)).toBe("—");
});

it("keeps extreme finite memory readable and rejects incomplete intervals", () => {
  expect(fmtMemory(Number.MAX_VALUE)).toBe("1.7976931348623157e+308 MiB");
  expect(fmtInterval([1, NaN])).toBe("—");
  expect(fmtInterval([1])).toBe("—");
});
