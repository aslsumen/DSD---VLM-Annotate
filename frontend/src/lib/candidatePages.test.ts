import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Candidate } from "../types";
import { api, CANDIDATE_PAGE_LIMIT, setWorkspaceSession } from "./api";
import { hiddenCandidates } from "./search";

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

describe("searchCandidates beyond the page limit", () => {
  beforeEach(() => void setWorkspaceSession(""));
  afterEach(() => vi.unstubAllGlobals());

  it.each([0, 1, CANDIDATE_PAGE_LIMIT - 1])("uses one request for %i candidates", async (count) => {
    const requests = server(rows(count));
    await expect(api.searchCandidates(3)).resolves.toHaveLength(count);
    expect(requests).toEqual(["/api/v1/searches/3/candidates?limit=1000"]);
  });

  it("checks each status when the first page is exactly full", async () => {
    const requests = server(rows(CANDIDATE_PAGE_LIMIT));
    await expect(api.searchCandidates(3)).resolves.toHaveLength(1000);
    expect(requests).toHaveLength(4);
  });

  it("reaches reviewed rows past the first page, without duplicates and in server order", async () => {
    // The last 300 are reviewed and sit beyond the first 1,000 rows.
    server(rows(1300, (index) => (index < 1000 ? null : index % 2 ? "true_positive" : "false_positive")));
    const result = await api.searchCandidates(3);
    expect(result.map((candidate) => candidate.id)).toEqual(Array.from({ length: 1300 }, (_, i) => i + 1));
  });

  it("reaches unreviewed rows hidden behind reviewed ones", async () => {
    server(rows(1500, (index) => (index < 1000 ? "true_positive" : null)));
    const result = await api.searchCandidates(3);
    expect(result).toHaveLength(1500);
    expect(hiddenCandidates({ candidates_total: 1500 }, result)).toBe(0);
  });

  it("reports what one status cannot return, and recovers it once rows are reviewed", async () => {
    const data = rows(1200);
    server(data);
    const before = await api.searchCandidates(3);
    expect(before).toHaveLength(1000);
    expect(hiddenCandidates({ candidates_total: 1200 }, before)).toBe(200);
    for (const row of data.slice(0, 200)) row.verdict = "true_positive";
    const after = await api.searchCandidates(3);
    expect(after).toHaveLength(1200);
  });

  it("fails as a whole when a follow-up request fails", async () => {
    let calls = 0;
    const full = rows(CANDIDATE_PAGE_LIMIT).map((row) => row.candidate);
    vi.stubGlobal("fetch", vi.fn(async () =>
      ++calls === 3
        ? new Response(JSON.stringify({ code: "BOOM", message: "boom" }), { status: 500 })
        : new Response(JSON.stringify(full))));
    await expect(api.searchCandidates(3)).rejects.toMatchObject({ code: "BOOM" });
  });
});

describe("hiddenCandidates", () => {
  it("never goes negative when the total is older than the list", () => {
    expect(hiddenCandidates({ candidates_total: 2 }, [1, 2, 3])).toBe(0);
  });
});
