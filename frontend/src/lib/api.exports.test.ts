import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, storeToken } from "./api";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  const storage = new Map<string, string>();
  vi.stubGlobal("window", {
    location: { origin: "https://workspace.example", pathname: "/" },
    localStorage: {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
      removeItem: (key: string) => storage.delete(key),
    },
  });
  vi.stubGlobal("fetch", fetchMock);
  storeToken("tok-export");
});

afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

describe("export client", () => {
  it("sends the selected format and inclusion options", async () => {
    fetchMock.mockResolvedValueOnce(
      Response.json(
        {
          export: {
            id: 4,
            project_id: null,
            dataset_id: 2,
            format: "thumos",
            status: "queued",
            include_unreviewed: true,
            include_rejected: true,
            item_count: 0,
            size_bytes: null,
            error_message: null,
            created_at: "2026-12-18T17:00:00Z",
            finished_at: null,
            has_file: false,
          },
          job: { id: 9 },
        },
        { status: 202 },
      ),
    );
    await api.createExport(2, true, "thumos", true);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/datasets/2/exports");
    const init = fetchMock.mock.calls[0]?.[1];
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      include_unreviewed: true,
      include_rejected: true,
      format: "thumos",
    });
  });

  it("defaults to the existing zip/OpenLABEL body for older callers", async () => {
    fetchMock.mockResolvedValueOnce(
      Response.json(
        {
          export: {
            id: 5,
            project_id: null,
            dataset_id: 2,
            format: "zip",
            status: "queued",
            include_unreviewed: false,
            include_rejected: false,
            item_count: 0,
            size_bytes: null,
            error_message: null,
            created_at: "2026-12-18T17:00:00Z",
            finished_at: null,
            has_file: false,
          },
          job: { id: 10 },
        },
        { status: 202 },
      ),
    );
    await api.createExport(2, false);
    // EXP-2: rejected candidates are left out unless asked for.
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({
      include_unreviewed: false,
      include_rejected: false,
      format: "zip",
    });
  });
});
