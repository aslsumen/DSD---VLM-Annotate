/** Shared review and progress calculations. */
import type { Candidate, Job, Search, UserRole } from "../types";

export type SearchStatus = "queued" | "running" | "done" | "partial" | "failed" | "canceled" | "incomplete" | "empty";
export type ReviewStatus = "unreviewed" | "accepted" | "rejected";

export interface SearchSummary {
  status: SearchStatus;
  /** 0..1 over all video jobs of the search. */
  progress: number;
  jobs: Job[];
  videosTotal: number;
  videosDone: number;
  videosFailed: number;
  adapters: string[];
  /** Latest job per video: re-runs and retries replace older attempts. */
  latestByVideo: Map<number, Job>;
}

/** Keeps the newest candidate-proposal job per video. */
export function latestJobsByVideo(jobs: Job[]): Map<number, Job> {
  const latest = new Map<number, Job>();
  for (const job of jobs) {
    if (job.kind !== "candidate_proposal" || job.video_id === null) {
      continue;
    }
    const current = latest.get(job.video_id);
    if (!current || job.id > current.id) {
      latest.set(job.video_id, job);
    }
  }
  return latest;
}

/** Aggregates the video jobs of one search into a single status (Design 4.4). */
export function summarizeSearch(jobs: Job[]): SearchSummary {
  const latestByVideo = latestJobsByVideo(jobs);
  const latest = [...latestByVideo.values()];
  const total = latest.length;
  const done = latest.filter((job) => job.status === "succeeded").length;
  const failed = latest.filter((job) => job.status === "failed").length;
  const canceled = latest.filter((job) => job.status === "canceled").length;
  const running = latest.some((job) => job.status === "running");
  const queued = latest.some((job) => job.status === "queued");

  let status: SearchStatus;
  if (total === 0) {
    status = "empty";
  } else if (running || (queued && done + failed + canceled > 0)) {
    status = "running";
  } else if (queued) {
    status = "queued";
  } else if (failed === total) {
    status = "failed";
  } else if (canceled === total) {
    status = "canceled";
  } else if (failed + canceled === total) {
    status = "incomplete";
  } else if (failed + canceled > 0) {
    status = "partial";
  } else {
    status = "done";
  }

  const progress =
    total === 0
      ? 0
      : latest.reduce((sum, job) => sum + (job.status === "succeeded" ? 1 : job.progress), 0) /
        total;
  const adapters = [...new Set(latest.map((job) => job.adapter_name).filter(Boolean))] as string[];

  return {
    status,
    progress: Math.min(1, Math.max(0, progress)),
    jobs: latest,
    videosTotal: total,
    videosDone: done,
    videosFailed: failed,
    adapters,
    latestByVideo,
  };
}

export function isActive(status: SearchStatus): boolean {
  return status === "queued" || status === "running";
}

/** Label for the manager's restart action on a terminal or partly stopped search. */
export function retryActionLabel(canceled: number, failed: number): string {
  if (canceled > 0 && failed > 0) return "Retry failed & canceled";
  if (canceled > 0) return "Retry canceled";
  return "Retry failed videos";
}

/** Label for running a search on the videos added to its dataset since it ran (DS-7). */
export function extendActionLabel(newVideos: number): string {
  return `Run on ${newVideos} new ${newVideos === 1 ? "video" : "videos"}`;
}

/** What the new videos are, shown next to the action. */
export function newVideosMessage(newVideos: number, canManage: boolean): string {
  const subject = newVideos === 1 ? "1 ready video of this dataset is" : `${newVideos} ready videos of this dataset are`;
  return canManage
    ? `${subject} not part of this search yet. Run the search on them to add their candidates to the same review queue; videos already processed are not run again.`
    : `${subject} not part of this search yet. A Dataset Administrator or Administrator can run the search on them.`;
}

/** History rows only get SearchOut (no jobs): derive Canceled from the additive count. */
export function historySearchStatus(
  search: { status: Search["status"]; failed_videos: number; canceled_videos?: number },
): SearchStatus {
  if (search.status === "failed") {
    const canceled = search.canceled_videos ?? 0;
    return canceled > 0 && canceled >= search.failed_videos ? "canceled" : "incomplete";
  }
  return search.status as SearchStatus;
}

export function reviewStatus(candidate: Candidate): ReviewStatus {
  if (!candidate.annotation) {
    return "unreviewed";
  }
  return candidate.annotation.verdict === "true_positive" ? "accepted" : "rejected";
}

export interface ReviewCounts {
  all: number;
  unreviewed: number;
  accepted: number;
  rejected: number;
}

export function countReview(candidates: Candidate[]): ReviewCounts {
  const counts: ReviewCounts = { all: candidates.length, unreviewed: 0, accepted: 0, rejected: 0 };
  for (const candidate of candidates) {
    counts[reviewStatus(candidate)] += 1;
  }
  return counts;
}

const TRAILING_STOPWORDS = new Set([
  "a", "an", "the", "of", "on", "in", "at", "to", "by", "and", "or", "with", "from", "for", "into", "is", "are",
]);

/**
 * Short automatic title for a long prompt (PR-3, "Could"): the prompt itself
 * when it is short, otherwise its first words, never ending on a small word.
 */
export function promptTitle(prompt: string, maxWords = 8, maxChars = 56): string {
  const clean = prompt.replace(/\s+/g, " ").trim().replace(/[.!?;:,]+$/, "");
  if (!clean) {
    return "Untitled search";
  }
  const words = clean.split(" ");
  let kept = words.slice(0, maxWords);
  while (kept.join(" ").length > maxChars && kept.length > 1) {
    kept = kept.slice(0, -1);
  }
  const truncated = kept.length < words.length;
  while (truncated && kept.length > 1 && TRAILING_STOPWORDS.has(kept[kept.length - 1].toLowerCase())) {
    kept = kept.slice(0, -1);
  }
  let title = kept.join(" ");
  if (title.length > maxChars) {
    title = title.slice(0, maxChars - 1).trimEnd();
  }
  if (truncated) {
    title = `${title}…`;
  }
  return title.charAt(0).toUpperCase() + title.slice(1);
}

/** Final timestamps: the reviewer's correction when present, otherwise the proposal. */
export function finalBounds(candidate: Candidate): { start: number; end: number } {
  const annotation = candidate.annotation;
  if (
    annotation &&
    annotation.corrected_start_seconds !== null &&
    annotation.corrected_end_seconds !== null
  ) {
    return { start: annotation.corrected_start_seconds, end: annotation.corrected_end_seconds };
  }
  return { start: candidate.start_seconds, end: candidate.end_seconds };
}

export function canReview(candidate: Candidate, user: { id: number; role: UserRole } | null): boolean {
  // Independent annotations: the API projects only this caller's decision, and
  // even an Administrator/Dataset Admin cannot overwrite somebody else's row.
  return !candidate.annotation || !user || candidate.annotation.reviewer_user_id === user.id;
}

export function canManage(role: UserRole): boolean {
  return role === "administrator" || role === "dataset_admin";
}

/** A decision saved on this screen, and when, on the same clock as the loads. */
export interface SavedReview {
  candidate: Candidate;
  at: number;
}

/**
 * Loaded rows with the decisions saved since that load started. A later load
 * reflects the server, including changes made elsewhere, so it wins.
 */
export function withSavedReviews(
  loaded: Candidate[],
  saved: Record<number, SavedReview>,
  loadStartedAt: number,
): Candidate[] {
  return loaded.map((candidate) => {
    const review = saved[candidate.id];
    return review && review.at > loadStartedAt ? review.candidate : candidate;
  });
}

/** "3 candidates", or "3 candidates loaded" when the list changed while it was read and the true total is unknown. */
export function candidateCount(count: number, changed: boolean): string {
  return `${count} ${count === 1 ? "candidate" : "candidates"}${changed ? " loaded" : ""}`;
}

/** Why some candidates are missing from a list that loaded only in part. */
export function partialLoadMessage(error: { code: string; message: string }): string {
  return error.code === "CANDIDATES_CHANGED" ? error.message : `The other candidates could not be loaded (${error.message}).`;
}

/** Candidates the server counts for a search but the list lacks (a failed page, or rows added since). */
export function hiddenCandidates(search: { candidates_total: number }, loaded: unknown[]): number {
  return Math.max(0, search.candidates_total - loaded.length);
}

export const PARTIAL_PREVIEW_WARNING =
  "Some previews unavailable — review using the source video.";

export interface JobRowDetail {
  text: string;
  title?: string;
  tone: "warning" | "danger";
}

/**
 * Visible detail shown beneath a search video row's status chip.
 * Canceled rows stay free of raw error codes; succeeded jobs with partial
 * clip extraction and incomplete/failed rows keep readable messages.
 */
export function jobRowDetail(
  outcome: Job["status"] | "done" | "incomplete",
  job: Pick<Job, "error_code" | "error_message"> | undefined,
  row: { error_message: string | null },
): JobRowDetail | null {
  if (outcome === "canceled") return null;
  if (outcome === "failed") {
    const text = job?.error_message || job?.error_code;
    return text ? { text, title: job?.error_message ?? job?.error_code ?? undefined, tone: "danger" } : null;
  }
  if (outcome === "incomplete") {
    const text = job?.error_message || row.error_message || job?.error_code;
    return text ? { text, title: text, tone: "warning" } : null;
  }
  if (outcome === "succeeded" || outcome === "done") {
    if (job?.error_code === "CLIP_EXTRACTION_PARTIAL") {
      return {
        text: PARTIAL_PREVIEW_WARNING,
        title: job.error_message ?? job.error_code,
        tone: "warning",
      };
    }
    const text = job?.error_message || job?.error_code;
    return text ? { text, title: job?.error_message ?? job?.error_code ?? undefined, tone: "warning" } : null;
  }
  return null;
}

export const ROLE_LABEL: Record<UserRole, string> = {
  administrator: "Administrator",
  dataset_admin: "Dataset Administrator",
  annotator: "Annotator",
};
