import { describe, expect, it } from "vitest";

import { ApiError } from "./api";
import { confirmsDatasetName, datasetDeleteErrorMessage, datasetDeletionSummary, matchesDatasetQuery } from "./datasets";

describe("matchesDatasetQuery", () => {
  it("matches every dataset for an empty or blank query", () => {
    expect(matchesDatasetQuery("Warehouse", "")).toBe(true);
    expect(matchesDatasetQuery("Warehouse", "   ")).toBe(true);
  });

  it("ignores case and accents", () => {
    expect(matchesDatasetQuery("Vidéos de Cuisine", "cuisine")).toBe(true);
    expect(matchesDatasetQuery("Vidéos de Cuisine", "VIDEOS")).toBe(true);
    expect(matchesDatasetQuery("Videos", "vidéo")).toBe(true);
  });

  it("needs every word, in any order", () => {
    expect(matchesDatasetQuery("Warehouse operations 2026", "2026 ware")).toBe(true);
    expect(matchesDatasetQuery("Warehouse operations", "warehouse driving")).toBe(false);
  });
});

describe("confirmsDatasetName", () => {
  it("accepts the name with other case and spaces only", () => {
    expect(confirmsDatasetName("Cooking", "  cooking ")).toBe(true);
    expect(confirmsDatasetName("Cooking", "Cook")).toBe(false);
    expect(confirmsDatasetName("Cooking", "")).toBe(false);
  });

  it("accepts a multiline name typed on one line", () => {
    expect(confirmsDatasetName("Line one\nLine two", "line one line two")).toBe(true);
    expect(confirmsDatasetName("A\r\n  B", "A B")).toBe(true);
    expect(confirmsDatasetName("A\nB", "AB")).toBe(false);
    expect(confirmsDatasetName("   ", "")).toBe(false);
  });
});

describe("datasetDeletionSummary", () => {
  it("counts videos and searches", () => {
    expect(datasetDeletionSummary(1, 1)).toMatch(/^1 video and 1 search are deleted/);
    expect(datasetDeletionSummary(3, 2)).toMatch(/^3 videos and 2 searches are deleted, with their candidates, preview clips, every review decision and every export/);
    expect(datasetDeletionSummary(0, 0)).toContain("This cannot be undone.");
  });
});

describe("datasetDeleteErrorMessage", () => {
  it.each([
    ["DATASET_BUSY", /still queued or running/],
    ["DATASET_NOT_FOUND", /no longer exists/],
  ])("explains %s", (code, text) => {
    expect(datasetDeleteErrorMessage(new ApiError(409, code, "server"))).toMatch(text);
  });

  it("identifies a standalone job or export", () => {
    const busy = (jobs: number, exports: number) => datasetDeleteErrorMessage(
      new ApiError(409, "DATASET_BUSY", "busy", { searches: 0, jobs, exports }),
    );
    expect(busy(1, 0)).toMatch(/Video processing/);
    expect(busy(0, 1)).toMatch(/An export/);
  });

  it("falls back to the server message", () => {
    expect(datasetDeleteErrorMessage(new ApiError(500, "HTTP_500", "Internal error"))).toBe("Internal error");
  });
});
