/** Pure formatting/accessibility helpers for the Admin Benchmarks evidence view. */
import type { BenchmarkRun } from "../types";

export type MetricTone = "good" | "warn" | "bad" | "neutral";

/** Fixed thresholds used only for colour; every number is printed alongside a bar. */
export function metricTone(value: number | null | undefined, thresholds: { good: number; warn: number }): MetricTone {
  if (value === null || value === undefined || !Number.isFinite(value)) return "neutral";
  if (value >= thresholds.good) return "good";
  if (value >= thresholds.warn) return "warn";
  return "bad";
}

export function recallTone(value: number | null | undefined): MetricTone {
  return metricTone(value, { good: 0.85, warn: 0.5 });
}

export function iouTone(value: number | null | undefined): MetricTone {
  return metricTone(value, { good: 0.7, warn: 0.4 });
}

export function barWidth(value: number | null | undefined, max = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value) || max <= 0) return "0%";
  return `${Math.max(0, Math.min(100, (value / max) * 100)).toFixed(1)}%`;
}

export function fmtNumber(value: number | null | undefined, digits = 3): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return value.toFixed(digits);
}

export function fmtPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

// The scorer converts bytes using 1024² despite the historical _mb field name.
export function fmtMemory(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) || value < 0 ? "—" : `${value.toFixed(1)} MiB`;
}

export function fmtSeconds(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return value < 0 ? "—" : `${value.toFixed(1)} s`;
}

export function fmtSigned(value: number | null | undefined, digits = 3): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value >= 0 ? "+" : "−"}${Math.abs(value).toFixed(digits)}`;
}

export function fmtInterval(values: number[] | [number, number] | null | undefined): string {
  if (!Array.isArray(values) || values.length < 2 || !Number.isFinite(values[0]) || !Number.isFinite(values[1])) return "—";
  return `[${values[0].toFixed(1)}, ${values[1].toFixed(1)}] s`;
}

export function runTitle(run: Pick<BenchmarkRun, "video" | "model" | "algorithm_mode" | "prompt_mode">): string {
  const mode = run.algorithm_mode === "n/a (label only)" ? run.model : `${run.model} ${run.algorithm_mode}`;
  return `${run.video} · ${mode} · ${run.prompt_mode}`;
}

export function modelDisplayName(model: string): string {
  if (model === "VideoJev-4B") return "VideoJev-4B · local GPU";
  if (model.startsWith("Gemini")) return `${model} · live API`;
  return model;
}

/** The 13 real runs grouped for the chart cards; order is stable for screenshots/tests. */
export function chartRuns(runs: BenchmarkRun[]): BenchmarkRun[] {
  return runs.filter((run) => run.id.startsWith("demo_") || run.id.includes("_clip_"));
}
