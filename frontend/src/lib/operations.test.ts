import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { loadHistory, loadSearch, prepareSearch } from "./operations";

const input = { prompt: "A person waves.", adapter_name: "mock" };

describe("native searches", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("replays an ambiguous launch with identical scope and key", async () => {
    const fetch = vi.fn().mockRejectedValueOnce(new Error("Response lost"))
      .mockResolvedValueOnce(Response.json({ id: 8, total_videos: 2 }, { status: 202 }));
    vi.stubGlobal("fetch", fetch);
    const launch = prepareSearch(4, input);
    await expect(launch()).rejects.toMatchObject({ code: "NETWORK_ERROR" });
    await expect(launch()).resolves.toMatchObject({ id: 8, total_videos: 2 });
    for (const [url, options] of fetch.mock.calls) {
      expect(url).toBe("/api/v1/datasets/4/searches");
      expect(options.method).toBe("POST");
      expect(JSON.parse(options.body)).toEqual(input);
      expect(options.headers.get("Idempotency-Key")).toBeTruthy();
    }
    expect(fetch.mock.calls[0][1].headers.get("Idempotency-Key")).toBe(fetch.mock.calls[1][1].headers.get("Idempotency-Key"));
  });

  it("keeps an empty run identifiable without reporting processed videos", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ id: 8, status: "done", total_videos: 0 })));
    await expect(prepareSearch(4, input)()).resolves.toMatchObject({ id: 8, total_videos: 0 });
  });

  it("stops a denied launch after the single native request", async () => {
    const fetch = vi.fn().mockResolvedValue(Response.json({}, { status: 403 }));
    vi.stubGlobal("fetch", fetch);
    await expect(prepareSearch(4, input)()).rejects.toMatchObject({ status: 403 });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("rejects a mismatched dataset/search link before loading candidates or jobs", async () => {
    const fetch = vi.fn().mockImplementation(async (url: string) =>
      Response.json(url.endsWith("/searches/8") ? { id: 8, dataset_id: 2 } : []));
    vi.stubGlobal("fetch", fetch);
    await expect(loadSearch(1, 8, new AbortController().signal)).rejects.toMatchObject({ status: 404 });
    expect(fetch.mock.calls.map(([url]) => url)).not.toContainEqual(expect.stringContaining("/candidates"));
  });

  it("derives history counts from the search list without fetching candidates", async () => {
    const fetch = vi.fn().mockResolvedValue(Response.json([{ id: 8, candidates_total: 2000, reviewed_total: 3 }]));
    vi.stubGlobal("fetch", fetch);
    const [row] = await loadHistory(4, new AbortController().signal);
    expect(row).toMatchObject({ total: 2000, reviewed: 3 });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][0]).toBe("/api/v1/datasets/4/searches?limit=500&offset=0");
  });

  it("reads the next history page when the first reaches the contract limit", async () => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json(Array(500).fill({ id: 8 })))
      .mockResolvedValueOnce(Response.json([{ id: 1 }]));
    vi.stubGlobal("fetch", fetch);
    expect(await api.listSearches(4)).toHaveLength(501);
    expect(fetch.mock.calls[1][0]).toBe("/api/v1/datasets/4/searches?limit=500&offset=500");
  });
});
