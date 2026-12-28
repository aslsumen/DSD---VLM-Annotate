import { describe, expect, it } from "vitest";

import type { Annotation, Candidate, Job } from "../types";
import {
  countReview,
  finalBounds,
  promptTitle,
  summarizeSearch,
  candidateCount,
  partialLoadMessage,
  canReview,
  retryActionLabel,
  extendActionLabel,
  newVideosMessage,
  historySearchStatus,
  jobRowDetail,
  PARTIAL_PREVIEW_WARNING,
} from "./search";

function job(overrides: Partial<Job>): Job {
  return {
    id: 1,
    kind: "candidate_proposal",
    status: "queued",
    project_id: 1,
    video_id: 1,
    action_id: 1,
    export_id: null,
    progress: 0,
    attempts: 0,
    max_attempts: 3,
    adapter_name: "mock",
    adapter_version: "1.0.0",
    error_code: null,
    error_message: null,
    available_at: "2026-11-19T10:00:00Z",
    created_at: "2026-11-19T10:00:00Z",
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

function annotation(overrides: Partial<Annotation>): Annotation {
  return {
    verdict: "true_positive",
    corrected_start_seconds: null,
    corrected_end_seconds: null,
    note: "",
    reviewer_user_id: 1,
    reviewer: "ana@example.com",
    created_at: "2026-11-19T10:00:00Z",
    updated_at: "2026-11-19T10:00:00Z",
    ...overrides,
  };
}

function candidate(overrides: Partial<Candidate>): Candidate {
  return {
    id: 1,
    job_id: 1,
    search_id: null,
    video_id: 1,
    action_id: 1,
    start_seconds: 10,
    end_seconds: 15,
    preview_start_seconds: 9,
    preview_end_seconds: 16,
    rank: 1,
    score: 0.9,
    model_notes: "",
    clip_status: "ready",
    clip_error: null,
    review_state: "unreviewed",
    annotation: null,
    ...overrides,
  };
}

describe("summarizeSearch", () => {
  it("reports empty, queued, running, done, partial and failed", () => {
    expect(summarizeSearch([]).status).toBe("empty");
    expect(summarizeSearch([job({ id: 1 }), job({ id: 2, video_id: 2 })]).status).toBe("queued");
    expect(
      summarizeSearch([job({ id: 1, status: "running", progress: 0.5 }), job({ id: 2, video_id: 2 })])
        .status,
    ).toBe("running");
    expect(
      summarizeSearch([job({ id: 1, status: "succeeded" }), job({ id: 2, video_id: 2 })]).status,
    ).toBe("running");
    expect(
      summarizeSearch([
        job({ id: 1, status: "succeeded" }),
        job({ id: 2, video_id: 2, status: "succeeded" }),
      ]).status,
    ).toBe("done");
    expect(
      summarizeSearch([job({ id: 1, status: "succeeded" }), job({ id: 2, video_id: 2, status: "failed" })])
        .status,
    ).toBe("partial");
    expect(summarizeSearch([job({ id: 1, status: "failed" })]).status).toBe("failed");
  });

  it("keeps only the latest job per video and averages progress", () => {
    const summary = summarizeSearch([
      job({ id: 1, status: "failed" }),
      job({ id: 5, status: "running", progress: 0.5 }),
      job({ id: 2, video_id: 2, status: "succeeded" }),
    ]);
    expect(summary.videosTotal).toBe(2);
    expect(summary.status).toBe("running");
    expect(summary.progress).toBeCloseTo(0.75);
  });

  it("counts failures separately from cancellations", () => {
    const canceled = job({ status: "canceled" });
    expect(summarizeSearch([canceled])).toMatchObject({ status: "canceled", videosFailed: 0 });
    expect(summarizeSearch([canceled, job({ video_id: 2, status: "failed" })]))
      .toMatchObject({ status: "incomplete", videosFailed: 1 });
    expect(summarizeSearch([canceled, job({ video_id: 2, status: "succeeded" })]))
      .toMatchObject({ status: "partial", videosDone: 1, videosFailed: 0 });
  });

  it("ignores export jobs", () => {
    expect(summarizeSearch([job({ kind: "dataset_export", video_id: null })]).status).toBe("empty");
  });
});

describe("review helpers", () => {
  it("counts review states", () => {
    expect(
      countReview([
        candidate({ id: 1 }),
        candidate({ id: 2, annotation: annotation({}) }),
        candidate({ id: 3, annotation: annotation({ verdict: "false_positive" }) }),
      ]),
    ).toEqual({ all: 3, unreviewed: 1, accepted: 1, rejected: 1 });
  });

  it("uses corrected bounds when present", () => {
    expect(finalBounds(candidate({}))).toEqual({ start: 10, end: 15 });
    expect(
      finalBounds(
        candidate({ annotation: annotation({ corrected_start_seconds: 11, corrected_end_seconds: 14 }) }),
      ),
    ).toEqual({ start: 11, end: 14 });
  });

  it("authorizes only the reviewer who saved the decision (independent rows)", () => {
    const member = { id: 2, role: "annotator" as const };
    const saved = candidate({ annotation: annotation({ reviewer_user_id: 1 }) });
    expect(canReview(candidate({}), member)).toBe(true);
    expect(canReview(saved, member)).toBe(false);
    expect(canReview(saved, { ...member, id: 1 })).toBe(true);
    expect(canReview(saved, null)).toBe(true);
    for (const role of ["dataset_admin", "administrator"] as const) {
      // Managers also review independently; another account's row is read-only.
      expect(canReview(saved, { ...member, role })).toBe(false);
      expect(canReview(saved, { ...member, id: 1, role })).toBe(true);
    }
    expect(canReview(candidate({ annotation: annotation({ reviewer_user_id: null }) }), member)).toBe(false);
  });
});

describe("candidateCount", () => {
  it("says the count is only what loaded when the list changed", () => {
    expect(candidateCount(3007, true)).toBe("3007 candidates loaded");
    expect(candidateCount(3007, false)).toBe("3007 candidates");
    expect(candidateCount(1, false)).toBe("1 candidate");
  });
});

describe("partialLoadMessage", () => {
  it("names the failure of a page", () => {
    expect(partialLoadMessage({ code: "INTERNAL", message: "boom" })).toBe("The other candidates could not be loaded (boom).");
  });

  it("explains a list that changed while it was read", () => {
    expect(partialLoadMessage({ code: "CANDIDATES_CHANGED", message: "changed" })).toBe("changed");
  });
});

describe("names", () => {
  it("builds a short title from a long prompt (PR-3)", () => {
    expect(promptTitle("A forklift enters the zone marked by orange lines on the floor.")).toBe(
      "A forklift enters the zone marked by orange…",
    );
    expect(promptTitle("A person is putting on a helmet.")).toBe("A person is putting on a helmet");
    expect(promptTitle("A worker walks into the loading area of the warehouse at night")).toBe(
      "A worker walks into the loading area…",
    );
    expect(promptTitle("person waves.")).toBe("Person waves");
    expect(promptTitle("   ")).toBe("Untitled search");
  });

});

describe("retryActionLabel", () => {
  it("names canceled and failed videos explicitly", () => {
    expect(retryActionLabel(0, 1)).toBe("Retry failed videos");
    expect(retryActionLabel(2, 0)).toBe("Retry canceled");
    expect(retryActionLabel(1, 1)).toBe("Retry failed & canceled");
  });
});

describe("extendActionLabel and newVideosMessage", () => {
  it("counts the new videos", () => {
    expect(extendActionLabel(1)).toBe("Run on 1 new video");
    expect(extendActionLabel(3)).toBe("Run on 3 new videos");
  });

  it("tells managers what the run does and others who can start it", () => {
    expect(newVideosMessage(1, true)).toMatch(/^1 ready video of this dataset is not part of this search yet\. Run the search/);
    expect(newVideosMessage(2, true)).toContain("videos already processed are not run again");
    expect(newVideosMessage(2, false)).toMatch(/^2 ready videos .* A Dataset Administrator or Administrator can run/);
  });
});

describe("historySearchStatus", () => {
  it("shows Canceled for an all-canceled failed search and keeps other failed rows incomplete", () => {
    expect(historySearchStatus({ status: "failed", failed_videos: 2, canceled_videos: 2 })).toBe("canceled");
    expect(historySearchStatus({ status: "failed", failed_videos: 2, canceled_videos: 1 })).toBe("incomplete");
    expect(historySearchStatus({ status: "failed", failed_videos: 2 })).toBe("incomplete");
    expect(historySearchStatus({ status: "done", failed_videos: 0, canceled_videos: 0 })).toBe("done");
    expect(historySearchStatus({ status: "partial", failed_videos: 1, canceled_videos: 1 })).toBe("partial");
  });
});

describe("jobRowDetail", () => {
  it("hides raw error codes on canceled rows", () => {
    expect(
      jobRowDetail("canceled", { error_code: "JOB_CANCELED", error_message: "Job canceled" }, { error_message: "Job canceled" }),
    ).toBeNull();
  });

  it("shows readable failure details on failed and incomplete rows", () => {
    expect(
      jobRowDetail("failed", { error_code: "ADAPTER_ERROR", error_message: "Quota project denied" }, { error_message: null }),
    ).toEqual({ text: "Quota project denied", title: "Quota project denied", tone: "danger" });
    expect(
      jobRowDetail("failed", { error_code: "ADAPTER_ERROR", error_message: null }, { error_message: null }),
    ).toEqual({ text: "ADAPTER_ERROR", title: "ADAPTER_ERROR", tone: "danger" });
    expect(
      jobRowDetail("incomplete", undefined, { error_message: "Worker exited unexpectedly" }),
    ).toEqual({ text: "Worker exited unexpectedly", title: "Worker exited unexpectedly", tone: "warning" });
  });

  it("shows a visible warning for succeeded/done jobs with CLIP_EXTRACTION_PARTIAL or warnings", () => {
    expect(
      jobRowDetail(
        "succeeded",
        { error_code: "CLIP_EXTRACTION_PARTIAL", error_message: "2/5 preview clips could not be extracted" },
        { error_message: null },
      ),
    ).toEqual({
      text: PARTIAL_PREVIEW_WARNING,
      title: "2/5 preview clips could not be extracted",
      tone: "warning",
    });
    expect(
      jobRowDetail("done", { error_code: "CLIP_EXTRACTION_PARTIAL", error_message: null }, { error_message: null }),
    ).toEqual({ text: PARTIAL_PREVIEW_WARNING, title: "CLIP_EXTRACTION_PARTIAL", tone: "warning" });
    expect(
      jobRowDetail("succeeded", { error_code: null, error_message: null }, { error_message: null }),
    ).toBeNull();
  });
});
