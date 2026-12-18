/** Stage-by-stage progress of one video's job (queued, preparing, scanning, ...). */
import { formatClock, buildStageRows, type StageRow, type StageState } from "../lib/stages";
import { percent } from "../lib/format";
import type { Job } from "../types";
import { ProgressBar } from "./ui";

const MARK: Record<StageState, string> = {
  done: "✔",
  running: "▶",
  pending: "○",
  skipped: "–",
  interrupted: "!",
};

const STATE_TEXT: Record<StageState, string> = {
  done: "done",
  running: "in progress",
  pending: "pending",
  skipped: "skipped",
  interrupted: "interrupted",
};

const HINTS: Record<string, string> = {
  preparing: "Reading the video and loading the model. Often near zero: the model stays loaded between videos.",
  analyzing: "The model is analysing the video.",
  finalizing: "Merging the findings and writing the candidate rows.",
};

function timeText(row: StageRow): string | null {
  if (row.state === "running") {
    const parts = [`elapsed ${formatClock(row.seconds)}`];
    if (row.etaSeconds !== null) parts.push(`~${formatClock(row.etaSeconds)} left`);
    return parts.join("   ");
  }
  if (row.state === "done" || row.state === "interrupted") {
    return row.key === "queued" ? `waited ${formatClock(row.seconds)}` : formatClock(row.seconds);
  }
  return null;
}

function StageItem({ row }: { row: StageRow }) {
  const time = timeText(row);
  return (
    <li className={`stages__item stages__item--${row.state}`} data-stage={row.key} data-state={row.state}>
      <span className="stages__mark" aria-hidden="true">
        {MARK[row.state]}
      </span>
      <div className="stages__body">
        <div className="stages__head">
          <span className="stages__label" title={HINTS[row.key]}>
            {row.label}
          </span>
          <span className="sr-only"> ({STATE_TEXT[row.state]})</span>
          {row.text ? <span className="stages__text tabular">{row.text}</span> : null}
          {row.failed > 0 ? <span className="stages__failed tabular">failed {row.failed}</span> : null}
          {time ? <span className="stages__time muted small tabular">{time}</span> : null}
        </div>
        {row.state === "running" && row.total !== null && row.done !== null ? (
          <ProgressBar value={row.done / row.total} label={`${row.label} progress`} />
        ) : null}
        {row.split ? <div className="stages__split muted small">└ {row.split}</div> : null}
        {row.note ? <div className="stages__split muted small">{row.note}</div> : null}
      </div>
    </li>
  );
}

export function JobStages({ job, id }: { job: Job; id: string }) {
  const rows = buildStageRows(job);
  if (rows.length === 0) {
    return (
      <div id={id} className="stages stages--empty muted small">
        {job.status === "queued"
          ? "Waiting for a worker. Stage detail appears once the video starts."
          : "No stage detail was recorded for this run."}
      </div>
    );
  }
  const resumed = job.stages?.resumed;
  return (
    <div id={id} className="stages">
      <div className="stages__overall small">
        <span>Overall {percent(job.status === "succeeded" ? 1 : job.progress)}</span>
        {resumed ? <span className="muted"> · resumed after an interruption</span> : null}
      </div>
      <ol className="stages__list" aria-label="Processing stages">
        {rows.map((row) => (
          <StageItem key={row.key} row={row} />
        ))}
      </ol>
    </div>
  );
}
