import type { SearchInput } from "../types";
import { api, newIdempotencyKey } from "./api";

export function prepareSearch(datasetId: number, input: SearchInput) {
  const key = newIdempotencyKey();
  return () => api.createSearch(datasetId, input, key);
}

export async function loadHistory(datasetId: number, signal: AbortSignal) {
  const searches = await api.listSearches(datasetId, signal);
  return searches.map(search => ({ search, total: search.candidates_total, reviewed: search.reviewed_total }));
}

export async function loadSearch(datasetId: number, searchId: number, signal: AbortSignal) {
  const [dataset, search, videos] = await Promise.all([
    api.getDataset(datasetId, signal),
    api.getSearch(datasetId, searchId, signal),
    api.listVideos(datasetId, signal),
  ]);
  const [{ candidates, partialError, changed }, jobs] = await Promise.all([
    api.searchCandidates(search.id, signal),
    Promise.all(search.videos.flatMap(row => row.job_id === null ? [] : [api.getJob(row.job_id, signal)])),
  ]);
  return { dataset, search, videos, candidates, partialError, changed, jobs };
}
