import { describe, expect, it } from "vitest";

import { withAnnotation } from "./api";
import type { Annotation, Candidate } from "../types";

const base = {
  id: 1,
  job_id: 1,
  video_id: 1,
  action_id: null,
  search_id: 1,
  start_seconds: 1,
  end_seconds: 2,
  preview_start_seconds: 1,
  preview_end_seconds: 2,
  rank: 1,
  score: 0.8,
  model_notes: "",
  clip_status: "ready",
  clip_error: null,
  review_state: "unreviewed",
  annotation: null,
} as Candidate;

const annotation: Annotation = {
  verdict: "true_positive",
  corrected_start_seconds: null,
  corrected_end_seconds: null,
  note: "",
  reviewer_user_id: 1,
  reviewer: "ana",
  created_at: "2026-12-04T10:00:00Z",
  updated_at: "2026-12-04T10:00:00Z",
};

describe("reversible review state", () => {
  it("marks a candidate reviewed and can clear it back to unreviewed", () => {
    const reviewed = withAnnotation(base, annotation);
    expect(reviewed.review_state).toBe("reviewed");
    expect(reviewed.annotation?.verdict).toBe("true_positive");

    const cleared = withAnnotation(reviewed, null);
    expect(cleared.review_state).toBe("unreviewed");
    expect(cleared.annotation).toBeNull();
  });
});
