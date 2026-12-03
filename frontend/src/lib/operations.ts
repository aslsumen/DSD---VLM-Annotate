import type { SearchInput } from "../types";
import { api, newIdempotencyKey } from "./api";

export function prepareSearch(datasetId: number, input: SearchInput) {
  const key = newIdempotencyKey();
  return () => api.createSearch(datasetId, input, key);
}

export async function loadHistory(datasetId: number, signal: AbortSignal) {
  const searches = await api.listSearches(datasetId, signal);
  return Promise.all(searches.map(async search => {
    const candidates = await api.searchCandidates(search.id, signal);
    return {
      search,
      total: candidates.length,
      reviewed: candidates.filter(candidate => candidate.annotation !== null).length,
      capped: candidates.length === 1000,
    };
  }));
}

export async function loadSearch(datasetId: number, searchId: number, signal: AbortSignal) {
  const [dataset, search, videos] = await Promise.all([
    api.getDataset(datasetId, signal),
    api.getSearch(datasetId, searchId, signal),
    api.listVideos(datasetId, signal),
  ]);
  const [candidates, jobs] = await Promise.all([
    api.searchCandidates(search.id, signal),
    Promise.all(search.videos.flatMap(row => row.job_id === null ? [] : [api.getJob(row.job_id, signal)])),
  ]);
  return { dataset, search, videos, candidates, jobs };
}
