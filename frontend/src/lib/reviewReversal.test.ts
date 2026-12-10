import { afterEach, describe, expect, it, vi } from "vitest";

import { api, withAnnotation } from "./api";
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

describe("review preconditions", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("round trips detail and save validators verbatim, using only the wildcard for creates", async () => {
    const calls: (string | null)[][] = [];
    vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
      const headers = new Headers(init.headers);
      calls.push([headers.get("If-Match"), headers.get("If-None-Match")]);
      return init.method === "DELETE" ? new Response(null, { status: 204 })
        : Response.json(base, { headers: { ETag: `"${calls.length}"` } });
    });
    const read = await api.getReview(1);
    const save = await api.upsertAnnotation(1, { verdict: "true_positive" }, read.etag);
    await api.deleteAnnotation(1, save.etag!);
    await api.upsertAnnotation(2, { verdict: "false_positive" }, null);
    expect(calls).toEqual([[null, null], ['"1"', null], ['"2"', null], [null, "*"]]);
  });

  it("preserves absent validators and structured conflict details", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(base))
      .mockResolvedValueOnce(Response.json({ code: "REVIEW_STALE_WRITE", message: "cleared", details: { current: null } }, { status: 412 })));
    expect((await api.getReview(1)).etag).toBeNull();
    await expect(api.upsertAnnotation(1, { verdict: "true_positive" }, '"7"')).rejects.toMatchObject({
      status: 412, code: "REVIEW_STALE_WRITE", details: { current: null },
    });
  });
});
