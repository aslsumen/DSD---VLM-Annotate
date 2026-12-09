import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Candidate } from "../types";
import { api, CANDIDATE_PAGE_LIMIT, setWorkspaceSession } from "./api";
import { hiddenCandidates, withSavedReviews } from "./search";

type Verdict = "true_positive" | "false_positive" | null;

/** Mirrors the server: filter, order by (video, start, rank), cut at `limit`. No offset. */
function server(rows: { candidate: Candidate; verdict: Verdict }[]) {
  const requests: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    requests.push(input);
    const query = new URL(input, "http://api.test").searchParams;
    const matching = rows
      .filter((row) => query.get("review_state") !== "unreviewed" || row.verdict === null)
      .filter((row) => !query.has("verdict") || row.verdict === query.get("verdict"))
      .map((row) => row.candidate)
      .sort((a, b) => a.video_id - b.video_id || a.start_seconds - b.start_seconds || a.rank - b.rank);
    return new Response(JSON.stringify(matching.slice(0, Number(query.get("limit")))));
  }));
  return requests;
}

const rows = (count: number, verdict: (index: number) => Verdict = () => null) =>
  Array.from({ length: count }, (_, index) => ({
    candidate: { id: index + 1, video_id: 1, start_seconds: index, rank: index + 1 } as Candidate,
    verdict: verdict(index),
  }));

const load = async () => (await api.searchCandidates(3)).candidates;

/** A full first page, then `failure` instead of the accepted candidates. */
function failingSupplement(failure: () => Response) {
  const full = rows(CANDIDATE_PAGE_LIMIT).map((row) => row.candidate);
  vi.stubGlobal("fetch", vi.fn(async (input: string) =>
    input.includes("verdict=true_positive") ? failure() : new Response(JSON.stringify(full))));
}

const apiFailure = (status: number) => () =>
  new Response(JSON.stringify({ code: "BOOM", message: "boom" }), { status });

function interruptedResponse(status: number) {
  return new Response(new ReadableStream<Uint8Array>({
    start(controller) { controller.enqueue(new TextEncoder().encode("[")); },
    pull(controller) { controller.error(new TypeError("Connection lost")); },
  }), { status });
}

describe("searchCandidates beyond the page limit", () => {
  beforeEach(() => void setWorkspaceSession(""));
  afterEach(() => vi.unstubAllGlobals());

  it.each([0, 1, CANDIDATE_PAGE_LIMIT - 1])("uses one request for %i candidates", async (count) => {
    const requests = server(rows(count));
    await expect(load()).resolves.toHaveLength(count);
    expect(requests).toEqual(["/api/v1/searches/3/candidates?limit=1000"]);
  });

  it("checks each status when the first page is exactly full", async () => {
    const requests = server(rows(CANDIDATE_PAGE_LIMIT));
    await expect(load()).resolves.toHaveLength(1000);
    expect(requests).toHaveLength(4);
  });

  it("reaches reviewed rows past the first page, without duplicates and in server order", async () => {
    // The last 300 are reviewed and sit beyond the first 1,000 rows.
    server(rows(1300, (index) => (index < 1000 ? null : index % 2 ? "true_positive" : "false_positive")));
    const result = await load();
    expect(result.map((candidate) => candidate.id)).toEqual(Array.from({ length: 1300 }, (_, i) => i + 1));
  });

  it("reaches unreviewed rows hidden behind reviewed ones", async () => {
    server(rows(1500, (index) => (index < 1000 ? "true_positive" : null)));
    const result = await load();
    expect(result).toHaveLength(1500);
    expect(hiddenCandidates({ candidates_total: 1500 }, result)).toBe(0);
  });

  it("reports what one status cannot return, and recovers it once rows are reviewed", async () => {
    const data = rows(1200);
    server(data);
    const before = await load();
    expect(before).toHaveLength(1000);
    expect(hiddenCandidates({ candidates_total: 1200 }, before)).toBe(200);
    for (const row of data.slice(0, 200)) row.verdict = "true_positive";
    const after = await load();
    expect(after).toHaveLength(1200);
  });

  it.each([500, 503])("keeps the first page when a status request answers %i", async (status) => {
    failingSupplement(apiFailure(status));
    const result = await api.searchCandidates(3);
    expect(result.candidates.map((candidate) => candidate.id)).toEqual(
      Array.from({ length: CANDIDATE_PAGE_LIMIT }, (_, i) => i + 1));
    expect(result.partialError).toMatchObject({ status, code: "BOOM" });
  });

  it("keeps the first page when a status request cannot reach the server", async () => {
    failingSupplement(() => { throw new TypeError("offline"); });
    const result = await api.searchCandidates(3);
    expect(result.candidates).toHaveLength(CANDIDATE_PAGE_LIMIT);
    expect(result.partialError).toMatchObject({ status: 0 });
  });

  it.each([401, 403, 404])("fails as a whole when a status request answers %i", async (status) => {
    failingSupplement(apiFailure(status));
    await expect(api.searchCandidates(3)).rejects.toMatchObject({ status });
  });

  it("keeps all first-page candidates when a supplemental response body is interrupted", async () => {
    failingSupplement(() => interruptedResponse(200));
    const result = await api.searchCandidates(3);
    expect(result.candidates).toEqual(rows(CANDIDATE_PAGE_LIMIT).map((row) => row.candidate));
    expect(result.partialError).toMatchObject({ status: 0, code: "NETWORK_ERROR" });
  });

  it.each([401, 403, 404])("preserves HTTP %i when its error body is interrupted", async (status) => {
    failingSupplement(() => interruptedResponse(status));
    await expect(api.searchCandidates(3)).rejects.toMatchObject({ status });
  });

  it("fails when the first page fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => apiFailure(500)()));
    await expect(api.searchCandidates(3)).rejects.toMatchObject({ status: 500 });
  });

  it("reports no partial error when everything loads", async () => {
    server(rows(CANDIDATE_PAGE_LIMIT));
    await expect(api.searchCandidates(3)).resolves.toMatchObject({ partialError: null });
  });
});

describe("hiddenCandidates", () => {
  it("never goes negative when the total is older than the list", () => {
    expect(hiddenCandidates({ candidates_total: 2 }, [1, 2, 3])).toBe(0);
  });
});

describe("withSavedReviews", () => {
  const row = (id: number, verdict: Verdict) =>
    ({ id, annotation: verdict ? { verdict } : null }) as Candidate;
  const saved = { 1: { candidate: row(1, "true_positive"), at: 2 } };

  it("shows a decision saved after the load started", () => {
    const [first, second] = withSavedReviews([row(1, null), row(2, null)], saved, 1);
    expect(first.annotation?.verdict).toBe("true_positive");
    expect(second.annotation).toBeNull();
  });

  it("lets a later load replace an earlier decision, including a cleared one", () => {
    expect(withSavedReviews([row(1, null)], saved, 3)[0].annotation).toBeNull();
    expect(withSavedReviews([row(1, "false_positive")], saved, 3)[0].annotation?.verdict).toBe("false_positive");
  });

  it("does not add a saved row that the load did not return", () => {
    expect(withSavedReviews([], saved, 1)).toEqual([]);
  });
});
