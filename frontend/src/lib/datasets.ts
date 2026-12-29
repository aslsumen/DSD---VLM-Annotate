/** Dataset list search and dataset deletion texts. */
import type { ApiError } from "./api";

/** Case- and accent-insensitive form used to compare dataset names. */
function fold(text: string): string {
  return text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLocaleLowerCase().trim();
}

/** True when every word of the query appears in the dataset name; an empty query matches all. */
export function matchesDatasetQuery(name: string, query: string): boolean {
  const target = fold(name);
  return fold(query).split(/\s+/).filter(Boolean).every((word) => target.includes(word));
}

/**
 * True when the typed confirmation is the dataset name, ignoring case and spacing.
 * A name may contain line breaks, which a one-line input cannot hold: every run of
 * whitespace counts as one space, so "Line one Line two" confirms "Line one\nLine two".
 */
export function confirmsDatasetName(name: string, typed: string): boolean {
  const normal = (value: string) => value.trim().replace(/\s+/g, " ").toLocaleLowerCase();
  return normal(typed) !== "" && normal(typed) === normal(name);
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** What a dataset deletion removes, shown before it is confirmed. */
export function datasetDeletionSummary(videos: number, searches: number): string {
  return (
    `${plural(videos, "video", "videos")} and ${plural(searches, "search", "searches")} are deleted, ` +
    "with their candidates, preview clips, every review decision and every export of this dataset. " +
    "Members lose access. This cannot be undone."
  );
}

export function datasetDeleteErrorMessage(error: ApiError): string {
  switch (error.code) {
    case "DATASET_BUSY": {
      const { searches, jobs, exports } = error.details ?? {};
      if (jobs && !searches && !exports) return "Video processing is still queued or running. Wait for it to finish before deleting this dataset.";
      if (exports && !searches && !jobs) return "An export is still queued or running. Wait for it to finish before deleting this dataset.";
      return "A search, video job or export is still queued or running. Cancel active searches or wait for processing to finish.";
    }
    case "DATASET_NOT_FOUND":
      return "This dataset no longer exists.";
    default:
      return error.message;
  }
}
