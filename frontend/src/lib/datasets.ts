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

/** True when the typed confirmation is the dataset name, ignoring case and surrounding spaces. */
export function confirmsDatasetName(name: string, typed: string): boolean {
  return typed.trim().toLocaleLowerCase() === name.trim().toLocaleLowerCase();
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
    case "DATASET_BUSY":
      return "A search or an export of this dataset is still queued or running. Cancel the search or wait for it to finish, then delete the dataset.";
    case "DATASET_NOT_FOUND":
      return "This dataset no longer exists.";
    default:
      return error.message;
  }
}
