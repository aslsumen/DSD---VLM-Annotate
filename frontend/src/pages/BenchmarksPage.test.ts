import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";

import source from "../../../docs/benchmarks/latest_benchmarks_summary.json";
import { api } from "../lib/api";
import { BenchmarksPage } from "./BenchmarksPage";

const fixture = {
  ...structuredClone(source),
  local_overlay: [],
  sources: { snapshot: "snapshot", local_overlay: "local", local_overlay_count: 0 },
};

let snapshot: typeof fixture;
beforeEach(() => {
  snapshot = structuredClone(fixture);
});

let load: (signal: AbortSignal) => Promise<unknown>;
vi.mock("../lib/hooks", () => ({
  useApiData: (loader: typeof load) => {
    load = loader;
    return { data: snapshot };
  },
}));

it("keeps the tuning status readable and omits HTTP codes from the reasons for exclusion", () => {
  const html = renderToStaticMarkup(createElement(BenchmarksPage));
  expect(html).toContain("No final choice yet");
  const excluded = html.split('class="bench-eliminated"')[1].split("</ul>")[0];
  expect(excluded).toContain("The usage limit was reached.");
  expect(excluded).not.toMatch(/\b[45]\d{2}\b/);
});

it("reports the observed cancellation and retry duration", () => {
  const html = renderToStaticMarkup(createElement(BenchmarksPage));
  expect(html).toContain("Processing was canceled for 1 video.");
  expect(html).toContain("The retry completed in 10.8 s.");
});

it("does not claim cancellation or completion when the requests failed", () => {
  const run = snapshot.long_video_stress.cooperative_cancel_restart;
  run.cancel_http = 409;
  run.retry_http = 503;
  const html = renderToStaticMarkup(createElement(BenchmarksPage));
  expect(html).toContain("Cancellation could not be confirmed.");
  expect(html).toContain("The retry request failed.");
  expect(html).not.toContain("The retry completed");
});

it("distinguishes an accepted request from a confirmed outcome", () => {
  const run = snapshot.long_video_stress.cooperative_cancel_restart;
  run.after_cancel.canceled_videos = 0;
  run.retry_status = "failed";
  const html = renderToStaticMarkup(createElement(BenchmarksPage));
  expect(html).toContain("Cancellation could not be confirmed.");
  expect(html).toContain("The retry failed after 10.8 s.");
});

it("renders unavailable stress timings and distinguishes zero from missing GPU counters", () => {
  Object.assign(snapshot.long_video_stress, { job_elapsed_s: null, queue_wait_s: null, final_status: null });
  Object.assign(snapshot.long_video_stress.engine, { peak_vram_mb: 1.5, oom_downgrades: 0, permanent_failed_windows: null });
  const html = renderToStaticMarkup(createElement(BenchmarksPage));
  expect(html).toContain("1.5 MiB");
  expect(html).toContain("Memory downgrades 0 · Failed windows —");
  expect(html).toContain("Job elapsed <strong>—</strong>");
});

it("renders an empty snapshot without asserting clip results", () => {
  snapshot.kpi_runs = [];
  snapshot.raw_vs_refined_examples = [];
  const html = renderToStaticMarkup(createElement(BenchmarksPage));
  expect(html).toContain("No benchmark runs available");
  expect(html).not.toContain("Refinement improved");
});

it("keeps GPU measurements and counters independent", () => {
  Object.assign(snapshot.kpi_runs[0].runtime, { peak_vram_mb: null, oom_downgrades: 7 });
  Object.assign(snapshot.long_video_stress.engine, { oom_downgrades: Infinity, permanent_failed_windows: 2 });
  const html = renderToStaticMarkup(createElement(BenchmarksPage));
  expect(html).toContain("Memory downgrades — · Failed windows 2");
  expect(html).not.toContain("Infinity");
  expect(html).toContain("OOM 7");
  expect(html).toContain("N/A · API");
  expect(html).toContain('role="region" aria-label="Results by run" tabindex="0"');
});

it.each(["duplicate", "status", "note", "command", "member", "example", "description", "prompt", "candidate", "cancel", "metrics", "tuning status", "tuning summary"])("rejects a malformed %s refresh before replacing results", async (fault) => {
  renderToStaticMarkup(createElement(BenchmarksPage));
  if (fault === "duplicate") snapshot.kpi_runs[1].id = snapshot.kpi_runs[0].id;
  else if (fault === "description") Object.assign(snapshot.adapter_contract.adapter_protocol.members[0], { description: {} });
  else if (fault === "prompt") Object.assign(snapshot.raw_vs_refined_examples[0], { raw_prompt: undefined });
  else if (fault === "candidate") Object.assign(snapshot.model_selection.candidates[0], { note: {} });
  else if (fault === "cancel") Object.assign(snapshot.long_video_stress.cooperative_cancel_restart.after_cancel, { status: {} });
  else if (fault === "metrics") Object.assign(snapshot.kpi_runs[0], { metrics: null });
  else if (fault === "tuning status") Object.assign(snapshot.tuning_note, { status: { text: "x" } });
  else if (fault === "tuning summary") Object.assign(snapshot.tuning_note, { summary: { text: "x" } });
  else if (fault === "note") Object.assign(snapshot, { evidence_notes: [{ text: "x" }] });
  else if (fault === "command") Object.assign(snapshot.adapter_contract.benchmark_entry_point, { commands: [42] });
  else if (fault === "member") Object.assign(snapshot.adapter_contract.adapter_protocol, { members: ["x"] });
  else if (fault === "example") Object.assign(snapshot, { raw_vs_refined_examples: [[]] });
  else Object.assign(snapshot.long_video_stress, { final_status: { invalid: true } });
  const request = vi.spyOn(api, "getAdminBenchmarks").mockResolvedValue(snapshot as unknown as Awaited<ReturnType<typeof api.getAdminBenchmarks>>);
  try {
    await expect(load(new AbortController().signal)).rejects.toThrow("benchmark snapshot");
  } finally {
    request.mockRestore();
  }
});

it("keeps historical dates, precision and hardware separate from the current sample", () => {
  const html = renderToStaticMarkup(createElement(BenchmarksPage));
  const history = html.split('aria-labelledby="bench-history-heading"')[1].split("</section>")[0];
  expect(history).toContain("2026-12-04");
  expect(history).toContain("not repeated");
  expect(history).not.toContain(source.environment.gpu);
  expect(history).toContain(">0.79</td>");
  expect(history).toContain(">0.87</td>");
  expect(html).toContain("cannot verify every query match");
});

it("accepts the archived snapshot with structured adapter members", async () => {
  renderToStaticMarkup(createElement(BenchmarksPage));
  const request = vi.spyOn(api, "getAdminBenchmarks").mockResolvedValue(snapshot as unknown as Awaited<ReturnType<typeof api.getAdminBenchmarks>>);
  try {
    await expect(load(new AbortController().signal)).resolves.toEqual(snapshot);
  } finally {
    request.mockRestore();
  }
});
