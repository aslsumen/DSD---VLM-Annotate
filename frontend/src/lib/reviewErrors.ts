/**
 * User-facing wording for the errors the review screen shows.
 *
 * The API messages are terse and sometimes developer-oriented (older connection
 * errors named a uvicorn command). Only the review screen maps them; ErrorNotice
 * keeps showing the original code as secondary detail.
 */
import { ApiError } from "./api";

const INVALID_INTERVAL = "INVALID_CORRECTED_INTERVAL";
const INVALID_INTERVAL_FALLBACK = "These start and end values are not valid for this video. Check the bounds and try again.";

const MESSAGES: Record<string, string> = {
  NETWORK_ERROR: "The server cannot be reached. Check your connection and try again.",
  TIMEOUT: "The server took too long to answer. Try again.",
  REVIEW_STALE_WRITE: "This decision changed since you loaded it.",
  REVIEW_CONFLICT: "Another save for your account landed at the same moment.",
  CANDIDATE_NOT_FOUND: "This candidate no longer exists.",
  HTTP_404: "This item is no longer available.",
  VIDEO_MISSING: "This candidate's video is no longer available.",
  RANGE_NOT_SATISFIABLE: "The video could not be streamed. Reload the player and try again.",
  CLIP_NOT_AVAILABLE: "No preview clip is available for this candidate yet.",
};

export function reviewErrorMessage(error: ApiError): string {
  if (error.code === INVALID_INTERVAL) {
    const reason = error.message.trim().replace(/\.+$/, "");
    return reason
      ? `These start and end values are not valid for this video: ${reason}.`
      : INVALID_INTERVAL_FALLBACK;
  }
  return MESSAGES[error.code] ?? error.message;
}

/** The same error with review-friendly wording; unknown errors are unchanged. */
export function friendlyReviewError(error: ApiError): ApiError {
  const message = reviewErrorMessage(error);
  return message === error.message
    ? error
    : new ApiError(error.status, error.code, message, error.details);
}
