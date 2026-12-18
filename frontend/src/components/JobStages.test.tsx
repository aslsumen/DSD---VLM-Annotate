import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { Job } from "../types";
import { JobStages } from "./JobStages";

function job(overrides: Partial<Job>): Job {
  return {
    id: 1,
    kind: "candidate_proposal",
    status: "running",
    project_id: null,
    video_id: 1,
    action_id: null,
    export_id: null,
    progress: 0.46,
    attempts: 1,
    max_attempts: 3,
    adapter_name: "videojev",
    adapter_version: "x",
    error_code: null,
    error_message: null,
    available_at: "2026-12-18T10:00:00+00:00",
    created_at: "2026-12-18T10:00:00+00:00",
    started_at: "2026-12-18T10:00:10+00:00",
    finished_at: null,
    server_now: "2026-12-18T10:20:00+00:00",
    ...overrides,
  };
}

const running = job({
  stages: {
    v: 1,
    attempt: 1,
    resumed: true,
    plan: ["queued", "preparing", "scanning", "refining", "finalizing", "clips"],
    live: {
      stage: "scanning",
      started_at: "2026-12-18T10:08:40+00:00",
      total: 149,
      done: 112,
      processed: 112,
      skipped: 0,
      failed: 2,
      cut_s: 65,
      model_s: 615,
      cache_hits: 0,
      oom_retries: 0,
      pass: 0,
      query_index: 0,
      query_count: 1,
    },
    summary: { queued: { status: "done", seconds: 12 }, preparing: { status: "done", seconds: 35 } },
  },
});

describe("JobStages", () => {
  it("renders the stages with accessible state text, a progress bar, the split and the failed count", () => {
    const html = renderToStaticMarkup(<JobStages job={running} id="stages-1" />);
    expect(html).toContain('id="stages-1"');
    expect(html).toContain("Overall 46%");
    expect(html).toContain("resumed after an interruption");
    expect(html).toContain("waited 0:12");
    expect(html).toContain("windows 112 / 149");
    expect(html).toContain("elapsed 11:20");
    expect(html).toContain("left");
    expect(html).toContain("cutting 1:05 · model (incl. decoding) 10:15");
    expect(html).toContain("failed 2");
    expect(html).toContain('role="progressbar"');
    expect(html).toContain('aria-valuenow="75"');
    expect(html).toContain('aria-label="Processing stages"');
    expect(html).toContain("(in progress)");
    expect(html).toContain("(pending)");
  });

  it("explains missing detail instead of rendering an empty list", () => {
    expect(renderToStaticMarkup(<JobStages job={job({ stages: null, status: "succeeded" })} id="x" />)).toContain(
      "No stage detail was recorded",
    );
    expect(renderToStaticMarkup(<JobStages job={job({ stages: null, status: "queued" })} id="x" />)).toContain(
      "Waiting for a worker",
    );
  });

  it("shows durations for a finished job and skipped stages", () => {
    const html = renderToStaticMarkup(
      <JobStages
        id="x"
        job={job({
          status: "succeeded",
          progress: 1,
          stages: {
            v: 1,
            attempt: 1,
            resumed: false,
            plan: ["queued", "scanning", "refining"],
            live: null,
            summary: {
              queued: { status: "done", seconds: 3 },
              scanning: { status: "done", seconds: 90, total: 10, processed: 10 },
              refining: { status: "empty", seconds: 0 },
            },
          },
        })}
      />,
    );
    expect(html).toContain("1:30");
    expect(html).toContain("skipped (nothing to do)");
    expect(html).not.toContain("elapsed");
  });
});
