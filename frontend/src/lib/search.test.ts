import { describe, expect, it } from "vitest";

import type { Annotation, Candidate, Job } from "../types";
import {
  countReview,
  finalBounds,
  promptTitle,
  summarizeSearch,
  candidateCount,
  partialLoadMessage,
  videoReviewers,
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

  it("finds the first reviewer of a video (REV-5)", () => {
    const list = [
      candidate({ id: 1, annotation: annotation({ reviewer: "late", created_at: "2026-11-19T12:00:00Z" }) }),
      candidate({ id: 2, annotation: annotation({ reviewer: "first", created_at: "2026-11-19T09:00:00Z" }) }),
      candidate({ id: 3, video_id: 2, annotation: annotation({ reviewer: "other" }) }),
    ];
    const owners = videoReviewers(list);
    expect(owners.get(1)).toBe("first");
    expect(owners.get(3)).toBeUndefined();
  });

  it("maps every video to its first reviewer in one pass, skipping undecided videos", () => {
    const list = [
      candidate({ id: 1, annotation: annotation({ reviewer: "late", created_at: "2026-11-19T12:00:00Z" }) }),
      candidate({ id: 2, annotation: annotation({ reviewer: "first", created_at: "2026-11-19T09:00:00Z" }) }),
      candidate({ id: 3, video_id: 2, annotation: annotation({ reviewer: "other" }) }),
      candidate({ id: 4, video_id: 3 }),
    ];
    expect(videoReviewers(list)).toEqual(new Map([[1, "first"], [2, "other"]]));
  });

  it("stays linear on a large list", () => {
    const list = Array.from({ length: 20_000 }, (_, i) =>
      candidate({ id: i, video_id: i % 50, annotation: annotation({ reviewer: `r${i}`, created_at: `2026-11-19T${String(10 + (i % 10)).padStart(2, "0")}:00:00Z` }) }));
    const started = performance.now();
    const owners = videoReviewers(list);
    expect(performance.now() - started).toBeLessThan(200);
    expect(owners.size).toBe(50);
    // The earliest time is hour 10, reached first by the lowest index of each video.
    expect(owners.get(7)).toBe("r7");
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
