import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Candidate } from "../types";
import { api, CANDIDATE_PAGE_LIMIT, CANDIDATE_READ_ATTEMPTS, setWorkspaceSession } from "./api";
import { hiddenCandidates, withSavedReviews } from "./search";

type Verdict = "true_positive" | "false_positive" | null;

/** Mirrors the server: order by (video, start, rank, id), then `offset` and `limit`. */
function server(rows: Candidate[]) {
  const requests: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    requests.push(input);
    const query = new URL(input, "http://api.test").searchParams;
    const offset = Number(query.get("offset") ?? 0);
    const ordered = [...rows].sort((a, b) =>
      a.video_id - b.video_id || a.start_seconds - b.start_seconds || a.rank - b.rank || a.id - b.id);
    return new Response(JSON.stringify(ordered.slice(offset, offset + Number(query.get("limit")))));
  }));
  return requests;
}

const rows = (count: number) =>
  Array.from({ length: count }, (_, index) =>
    ({ id: index + 1, video_id: 1 + Math.floor(index / 700), start_seconds: index % 700, rank: 1 }) as Candidate);

const load = async () => (await api.searchCandidates(3)).candidates;
const url = (offset: number) => `/api/v1/searches/3/candidates?limit=${CANDIDATE_PAGE_LIMIT}&offset=${offset}`;

/** Full pages, then `failure` instead of the page at `offset`. */
function failingPage(failure: () => Response, offset = CANDIDATE_PAGE_LIMIT) {
  const all = rows(CANDIDATE_PAGE_LIMIT * 3);
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const from = Number(new URL(input, "http://api.test").searchParams.get("offset"));
    return from === offset ? failure() : new Response(JSON.stringify(all.slice(from, from + CANDIDATE_PAGE_LIMIT)));
  }));
}

const apiFailure = (status: number) => () =>
  new Response(JSON.stringify({ code: "BOOM", message: "boom" }), { status });

function interruptedResponse(status: number) {
  return new Response(new ReadableStream<Uint8Array>({
    start(controller) { controller.enqueue(new TextEncoder().encode("[")); },
    pull(controller) { controller.error(new TypeError("Connection lost")); },
  }), { status });
}

describe("searchCandidates paging", () => {
  beforeEach(() => void setWorkspaceSession(""));
  afterEach(() => vi.unstubAllGlobals());

  it.each([0, 1, CANDIDATE_PAGE_LIMIT - 1])("uses one request for %i candidates", async (count) => {
    const requests = server(rows(count));
    await expect(load()).resolves.toHaveLength(count);
    expect(requests).toEqual([url(0)]);
  });

  it("asks for one more page when a page is exactly full", async () => {
    const requests = server(rows(CANDIDATE_PAGE_LIMIT));
    await expect(load()).resolves.toHaveLength(CANDIDATE_PAGE_LIMIT);
    expect(requests).toEqual([url(0), url(CANDIDATE_PAGE_LIMIT)]);
  });

  it("reads every candidate of a large search, in server order and without duplicates", async () => {
    const data = rows(2500);
    const requests = server(data);
    const result = await load();
    expect(result.map((candidate) => candidate.id)).toEqual(data.map((candidate) => candidate.id));
    expect(requests).toEqual([url(0), url(1000), url(2000)]);
    expect(hiddenCandidates({ candidates_total: 2500 }, result)).toBe(0);
  });

  it("does not depend on review status: accepted, rejected and unreviewed are all listed", async () => {
    const data = rows(1800).map((candidate, index) => ({
      ...candidate,
      annotation: index % 3 ? null : { verdict: index % 2 ? "true_positive" : "false_positive" },
    }) as Candidate);
    server(data);
    const result = await load();
    expect(result).toHaveLength(1800);
    expect(result.filter((candidate) => candidate.annotation).length).toBe(600);
  });

  it("starts over when a candidate is added between two pages, and lists it", async () => {
    const data = rows(CANDIDATE_PAGE_LIMIT + 10);
    const added = { ...data[0], id: 9999, start_seconds: -1 } as Candidate;
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string) => {
      requests.push(input);
      const offset = Number(new URL(input, "http://api.test").searchParams.get("offset"));
      // The new row, ordered first, appears after the first page: every later row shifts by one.
      const current = requests.length === 1 ? data : [added, ...data];
      return new Response(JSON.stringify(current.slice(offset, offset + CANDIDATE_PAGE_LIMIT)));
    }));
    const result = await api.searchCandidates(3);
    const ids = result.candidates.map((candidate) => candidate.id);
    expect(ids).toContain(9999);
    expect(ids).toHaveLength(CANDIDATE_PAGE_LIMIT + 11);
    expect(new Set(ids).size).toBe(ids.length);
    expect(result.partialError).toBeNull();
    // The second read saw no change, so the server's total can be trusted again.
    expect(result.changed).toBe(false);
    expect(requests).toEqual([url(0), url(1000), url(0), url(1000)]);
  });

  it("reports a list that keeps changing instead of reading forever", async () => {
    let size = CANDIDATE_PAGE_LIMIT + 10;
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string) => {
      requests.push(input);
      const offset = Number(new URL(input, "http://api.test").searchParams.get("offset"));
      // Each first page is followed by a new row ordered first.
      const current = rows(size).map((candidate) => ({ ...candidate, start_seconds: candidate.start_seconds + 1 }));
      const extra = Array.from({ length: size - CANDIDATE_PAGE_LIMIT - 10 }, (_, i) =>
        ({ id: 100_000 + i, video_id: 0, start_seconds: i, rank: 1 }) as Candidate);
      const list = [...extra, ...current];
      if (offset === 0) size += 1;
      return new Response(JSON.stringify(list.slice(offset, offset + CANDIDATE_PAGE_LIMIT)));
    }));
    const result = await api.searchCandidates(3);
    expect(result.partialError).toMatchObject({ code: "CANDIDATES_CHANGED" });
    expect(result.changed).toBe(true);
    // The rows of every read are kept, once each: every original row and the added ones that were read.
    const ids = result.candidates.map((candidate) => candidate.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids).toEqual(expect.arrayContaining([...rows(CANDIDATE_PAGE_LIMIT + 10).map((c) => c.id), 100_000, 100_001]));
    expect(requests).toHaveLength(2 * CANDIDATE_READ_ATTEMPTS);
  });

  it("reads every page of a large list that changes during every read", async () => {
    const original = rows(3005);
    let added = 0;
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string) => {
      requests.push(input);
      const offset = Number(new URL(input, "http://api.test").searchParams.get("offset"));
      // After each first page, a new row ordered first shifts every later page.
      const extra = Array.from({ length: added }, (_, i) => ({ id: 50_000 + i, video_id: 0, start_seconds: i, rank: 1 }) as Candidate);
      if (offset === 0) added += 1;
      return new Response(JSON.stringify([...extra, ...original].slice(offset, offset + CANDIDATE_PAGE_LIMIT)));
    }));
    const result = await api.searchCandidates(3);
    expect(result.partialError).toMatchObject({ code: "CANDIDATES_CHANGED" });
    const ids = new Set(result.candidates.map((candidate) => candidate.id));
    // No original row is lost, even on the third and fourth pages.
    expect(original.every((candidate) => ids.has(candidate.id))).toBe(true);
    expect(ids.size).toBe(result.candidates.length);
    // Each read goes to the last page: offsets 0, 1000, 2000 and 3000, three times.
    expect(requests).toHaveLength(4 * CANDIDATE_READ_ATTEMPTS);
  });

  /** A row added after the first page, then `reread` answers the first page of the new read. */
  function overlapThen(reread: () => Response) {
    const data = rows(CANDIDATE_PAGE_LIMIT + 5);
    const added = { ...data[0], id: 9999, start_seconds: -1 } as Candidate;
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string) => {
      requests.push(input);
      if (requests.length === 3) return reread();
      const offset = Number(new URL(input, "http://api.test").searchParams.get("offset"));
      const current = requests.length === 1 ? data : [added, ...data];
      return new Response(JSON.stringify(current.slice(offset, offset + CANDIDATE_PAGE_LIMIT)));
    }));
    return { data, requests };
  }

  it.each([503, 500])("keeps the rows read before a new read whose first page answers %i", async (status) => {
    const { data, requests } = overlapThen(apiFailure(status));
    const result = await api.searchCandidates(3);
    expect(requests).toEqual([url(0), url(1000), url(0)]);
    // Every row of the interrupted read, in server order: nothing that was shown is lost.
    expect(result.candidates.map((candidate) => candidate.id)).toEqual(data.map((candidate) => candidate.id));
    expect(result.partialError).toMatchObject({ status, code: "BOOM" });
    expect(result.changed).toBe(true);
  });

  it("reports the change when a later page fails after a shift in the same read", async () => {
    const data = rows(3005);
    const added = { ...data[0], id: 9999, start_seconds: -1 } as Candidate;
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: string) => {
      requests.push(input);
      const offset = Number(new URL(input, "http://api.test").searchParams.get("offset"));
      // A row inserted before the second page, then the third page fails.
      if (offset === 2 * CANDIDATE_PAGE_LIMIT) return apiFailure(503)();
      const current = requests.length === 1 ? data : [added, ...data];
      return new Response(JSON.stringify(current.slice(offset, offset + CANDIDATE_PAGE_LIMIT)));
    }));
    const result = await api.searchCandidates(3);
    expect(requests).toEqual([url(0), url(1000), url(2000)]);
    expect(result.candidates).toHaveLength(2 * CANDIDATE_PAGE_LIMIT - 1);
    expect(result.partialError).toMatchObject({ status: 503, code: "BOOM" });
    // The 503 is the error shown, but the total of 3,005 is known to be out of date.
    expect(result.changed).toBe(true);
  });

  it("keeps the rows read before a new read that cannot reach the server", async () => {
    overlapThen(() => { throw new TypeError("offline"); });
    const result = await api.searchCandidates(3);
    expect(result.candidates).toHaveLength(CANDIDATE_PAGE_LIMIT + 5);
    expect(result.partialError).toMatchObject({ status: 0 });
  });

  it.each([401, 403, 404])("still fails as a whole when a new read answers %i", async (status) => {
    overlapThen(apiFailure(status));
    await expect(api.searchCandidates(3)).rejects.toMatchObject({ status });
  });

  it("still stops at a cancellation during a new read", async () => {
    const controller = new AbortController();
    overlapThen(() => {
      controller.abort();
      return controller.signal.throwIfAborted() as never;
    });
    await expect(api.searchCandidates(3, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
  });

  it.each([500, 503])("keeps the pages already read when a later page answers %i", async (status) => {
    failingPage(apiFailure(status), 2 * CANDIDATE_PAGE_LIMIT);
    const result = await api.searchCandidates(3);
    expect(result.candidates.map((candidate) => candidate.id)).toEqual(
      Array.from({ length: 2 * CANDIDATE_PAGE_LIMIT }, (_, i) => i + 1));
    expect(result.partialError).toMatchObject({ status, code: "BOOM" });
    // Nothing shifted, so the server's total still tells how many are missing.
    expect(result.changed).toBe(false);
  });

  it("keeps the first page when a later page cannot reach the server", async () => {
    failingPage(() => { throw new TypeError("offline"); });
    const result = await api.searchCandidates(3);
    expect(result.candidates).toHaveLength(CANDIDATE_PAGE_LIMIT);
    expect(result.partialError).toMatchObject({ status: 0 });
  });

  it.each([401, 403, 404])("fails as a whole when a later page answers %i", async (status) => {
    failingPage(apiFailure(status));
    await expect(api.searchCandidates(3)).rejects.toMatchObject({ status });
  });

  it("keeps the first page when a later response body is interrupted", async () => {
    failingPage(() => interruptedResponse(200));
    const result = await api.searchCandidates(3);
    expect(result.candidates).toEqual(rows(CANDIDATE_PAGE_LIMIT));
    expect(result.partialError).toMatchObject({ status: 0, code: "NETWORK_ERROR" });
  });

  it.each([401, 403, 404])("preserves HTTP %i when its error body is interrupted", async (status) => {
    failingPage(() => interruptedResponse(status));
    await expect(api.searchCandidates(3)).rejects.toMatchObject({ status });
  });

  it.each([500, 0])("fails when the first page fails (status %i)", async (status) => {
    failingPage(status ? apiFailure(status) : () => { throw new TypeError("offline"); }, 0);
    await expect(api.searchCandidates(3)).rejects.toMatchObject({ status });
  });

  it("stops at a cancellation instead of returning a partial list", async () => {
    const controller = new AbortController();
    vi.stubGlobal("fetch", vi.fn(async (input: string) => {
      if (input.endsWith(`offset=${CANDIDATE_PAGE_LIMIT}`)) controller.abort();
      controller.signal.throwIfAborted();
      return new Response(JSON.stringify(rows(CANDIDATE_PAGE_LIMIT)));
    }));
    await expect(api.searchCandidates(3, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
  });

  it("reports no partial error when everything loads", async () => {
    server(rows(CANDIDATE_PAGE_LIMIT));
    await expect(api.searchCandidates(3)).resolves.toMatchObject({ partialError: null, changed: false });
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
