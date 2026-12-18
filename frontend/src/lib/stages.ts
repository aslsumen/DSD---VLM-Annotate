/**
 * Per-video stage progress of a processing job (see backend app/job_stages.py).
 *
 * Pure view logic: turns the stored stage record plus the server clock into the rows the UI shows.
 * Elapsed time is measured against `server_now`, never the browser clock, so a skewed laptop clock
 * cannot show negative or inflated times.
 */
import type { Job, JobStageLive, JobStages, JobStageSummary } from "../types";

export type StageState = "done" | "running" | "pending" | "skipped" | "interrupted";

export interface StageRow {
  key: string;
  label: string;
  state: StageState;
  /** Wall time of the stage: elapsed while running, total once finished, null when unknown. */
  seconds: number | null;
  /** Remaining time estimate; only scanning and clips, only with enough finished units. */
  etaSeconds: number | null;
  /** Main progress line, e.g. "windows 112 / 149". */
  text: string | null;
  /** Secondary line, e.g. the cut / model split. */
  split: string | null;
  /** Units done / total for a progress bar, null when the total is unknown or zero. */
  done: number | null;
  total: number | null;
  failed: number;
  note: string | null;
}

const LABELS: Record<string, string> = {
  queued: "Queued",
  preparing: "Preparing",
  analyzing: "Analyzing",
  scanning: "Scanning",
  refining: "Refining",
  verifying: "Verifying",
  finalizing: "Finalizing",
  clips: "Clips",
};

const DEFAULT_PLAN = ["queued", "preparing", "scanning", "refining", "finalizing", "clips"];

/** Estimates need a few finished units: one or two say nothing about the rate. */
export const MIN_UNITS_FOR_ETA = 3;

/** `m:ss`, or `h:mm:ss` from one hour. */
export function formatClock(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) {
    return "—";
  }
  const total = Math.max(0, Math.round(seconds));
  const s = total % 60;
  const m = Math.floor(total / 60) % 60;
  const h = Math.floor(total / 3600);
  const two = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`;
}

/** Seconds from `from` to `to` (ISO strings); null when either does not parse. */
export function secondsBetween(from: string | null | undefined, to: string | null | undefined): number | null {
  if (!from || !to) return null;
  const a = Date.parse(from);
  const b = Date.parse(to);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return null;
  return Math.max(0, (b - a) / 1000);
}

/**
 * Remaining seconds for a running scan or clips stage. Scan uses only windows actually scored in this
 * run and the cut + model time they took (resumed windows replay in an instant and would make the rate
 * look far too fast); clips use their own elapsed time. Null below MIN_UNITS_FOR_ETA units, for one-window
 * videos, and for stages without a known total.
 */
export function etaSeconds(live: JobStageLive, elapsed: number | null): number | null {
  if (live.stage !== "scanning" && live.stage !== "clips") return null;
  if (live.total <= 0) return null;
  const remaining = live.total - live.done;
  if (remaining <= 0) return null;
  let perUnit: number;
  if (live.stage === "scanning") {
    if (live.processed < MIN_UNITS_FOR_ETA) return null;
    perUnit = (live.cut_s + live.model_s) / live.processed;
  } else {
    if (live.done < MIN_UNITS_FOR_ETA || elapsed === null) return null;
    perUnit = elapsed / live.done;
  }
  return Number.isFinite(perUnit) && perUnit > 0 ? remaining * perUnit : null;
}

function windowCounts(c: { processed: number; skipped: number; failed: number; oom_retries: number; cache_hits: number }): string | null {
  const parts: string[] = [];
  if (c.skipped > 0) parts.push(`${c.skipped} resumed`);
  if (c.cache_hits > 0) parts.push(`${c.cache_hits} from feature cache`);
  if (c.oom_retries > 0) parts.push(`${c.oom_retries} memory retries`);
  return parts.length ? parts.join(" · ") : null;
}

function splitText(c: { cut_s: number; model_s: number }): string | null {
  if (!(c.cut_s > 0 || c.model_s > 0)) return null;
  return `cutting ${formatClock(c.cut_s)} · model (incl. decoding) ${formatClock(c.model_s)}`;
}

function runningRow(key: string, live: JobStageLive, serverNow: string | null | undefined): StageRow {
  const elapsed = secondsBetween(live.started_at, serverNow);
  const row: StageRow = {
    key,
    label: LABELS[key] ?? key,
    state: "running",
    seconds: elapsed,
    etaSeconds: etaSeconds(live, elapsed),
    text: null,
    split: null,
    done: null,
    total: null,
    failed: live.failed,
    note: null,
  };
  if (key === "scanning") {
    row.text = live.total > 0 ? `windows ${live.done} / ${live.total}` : "windows …";
    row.split = splitText(live);
    row.note = windowCounts(live);
    row.done = live.total > 0 ? live.done : null;
    row.total = live.total > 0 ? live.total : null;
  } else if (key === "refining") {
    // Total passes are unknown (each pass depends on what the last one found): show the pass, no ETA.
    const query = live.query_count > 1 ? ` · prompt ${live.query_index + 1} / ${live.query_count}` : "";
    row.text = live.pass > 0 ? `pass ${live.pass}${query}` : "starting";
    if (live.total > 0) {
      row.text += ` · windows ${live.done} / ${live.total}`;
      row.done = live.done;
      row.total = live.total;
    }
    row.split = splitText(live);
    row.note = windowCounts(live);
  } else if (key === "verifying") {
    row.text = live.total > 0 ? `events ${live.done} / ${live.total}` : null;
  } else if (key === "clips") {
    row.text = live.total > 0 ? `${live.done} / ${live.total}` : null;
    row.done = live.total > 0 ? live.done : null;
    row.total = live.total > 0 ? live.total : null;
  }
  return row;
}

function finishedRow(key: string, entry: JobStageSummary): StageRow {
  const state: StageState = entry.status === "empty" ? "skipped" : entry.status === "interrupted" ? "interrupted" : "done";
  const processed = entry.processed ?? 0;
  const row: StageRow = {
    key,
    label: LABELS[key] ?? key,
    state,
    seconds: state === "skipped" ? null : entry.seconds,
    etaSeconds: null,
    text: null,
    split: null,
    done: null,
    total: null,
    failed: entry.failed ?? 0,
    note: null,
  };
  if (state === "skipped") {
    row.text = "skipped (nothing to do)";
    return row;
  }
  if (key === "scanning") {
    row.text = entry.total !== undefined ? `windows ${processed + (entry.skipped ?? 0)} / ${entry.total}` : null;
  } else if (key === "refining") {
    row.text = entry.passes ? `${entry.passes} ${entry.passes === 1 ? "pass" : "passes"}` : null;
  } else if (key === "clips") {
    row.text = entry.total !== undefined ? `${(entry.processed ?? 0) + (entry.failed ?? 0)} / ${entry.total}` : null;
  }
  if (key === "scanning" || key === "refining") {
    row.split = splitText({ cut_s: entry.cut_s ?? 0, model_s: entry.model_s ?? 0 });
    row.note = windowCounts({
      processed,
      skipped: entry.skipped ?? 0,
      failed: entry.failed ?? 0,
      oom_retries: entry.oom_retries ?? 0,
      cache_hits: entry.cache_hits ?? 0,
    });
  }
  return row;
}

/**
 * Rows for one job, in plan order. A stage is running only while the job is running and the API sent a
 * live part (it does so only for the current attempt); otherwise the finished stages come from the summary
 * and the rest stay pending.
 */
export function buildStageRows(job: Pick<Job, "status" | "stages" | "server_now">): StageRow[] {
  const stages: JobStages | null | undefined = job.stages;
  if (!stages) return [];
  const plan = stages.plan?.length ? stages.plan : DEFAULT_PLAN;
  const live = job.status === "running" ? stages.live : null;
  return plan.map((key) => {
    const entry = stages.summary?.[key];
    if (live && live.stage === key) return runningRow(key, live, job.server_now);
    if (entry) return finishedRow(key, entry);
    return {
      key,
      label: LABELS[key] ?? key,
      state: "pending",
      seconds: null,
      etaSeconds: null,
      text: key === "refining" ? "shows the pass number, no ETA: how many passes is not known upfront" : null,
      split: null,
      done: null,
      total: null,
      failed: 0,
      note: null,
    } satisfies StageRow;
  });
}

/** One-line status for a collapsed row, e.g. "Scanning · windows 112 / 149 · ~3:40 left". */
export function stageHeadline(job: Pick<Job, "status" | "stages" | "server_now">): string | null {
  const running = buildStageRows(job).find((row) => row.state === "running");
  if (!running) return null;
  const parts = [running.label];
  if (running.text) parts.push(running.text);
  if (running.etaSeconds !== null) parts.push(`~${formatClock(running.etaSeconds)} left`);
  return parts.join(" · ");
}
