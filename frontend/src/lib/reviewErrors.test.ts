import { describe, expect, it } from "vitest";

import { ApiError } from "./api";
import { friendlyReviewError, reviewErrorMessage } from "./reviewErrors";

describe("review error wording", () => {
  it("replaces the developer-oriented connection message", () => {
    const error = new ApiError(
      0,
      "NETWORK_ERROR",
      "Could not reach the API. Is the backend running? Start it with `uvicorn app.main:app --port 8000` in backend/ and retry.",
    );
    const friendly = friendlyReviewError(error);
    expect(friendly.message).toBe("The server cannot be reached. Check your connection and try again.");
    expect(friendly.message).not.toMatch(/uvicorn/);
    expect(friendly.code).toBe("NETWORK_ERROR");
  });

  it("explains a stale write while keeping the code and details", () => {
    const details = { current: null };
    const error = new ApiError(412, "REVIEW_STALE_WRITE", "your decision changed or no longer exists; reload it and try again", details);
    const friendly = friendlyReviewError(error);
    expect(friendly.status).toBe(412);
    expect(friendly.code).toBe("REVIEW_STALE_WRITE");
    expect(friendly.details).toBe(details);
    expect(friendly.message).toBe("This decision changed since you loaded it. Your edits are still here.");
  });

  it("covers the review conflicts, missing rows and media errors", () => {
    expect(reviewErrorMessage(new ApiError(409, "REVIEW_CONFLICT", "another save ..."))).toMatch(/still here/);
    expect(reviewErrorMessage(new ApiError(404, "CANDIDATE_NOT_FOUND", "candidate 7 does not exist"))).toBe(
      "This candidate no longer exists.",
    );
    expect(reviewErrorMessage(new ApiError(404, "HTTP_404", "Not Found"))).toBe("This item is no longer available.");
    expect(reviewErrorMessage(new ApiError(416, "RANGE_NOT_SATISFIABLE", "requested range is outside the file"))).toMatch(
      /could not be streamed/,
    );
    expect(reviewErrorMessage(new ApiError(422, "INVALID_CORRECTED_INTERVAL", "the corrected interval must contain at least one whole frame"))).toMatch(
      /not valid for this video/,
    );
    expect(reviewErrorMessage(new ApiError(409, "VIDEO_MISSING", "the candidate's video no longer exists"))).toBe(
      "This candidate's video is no longer available.",
    );
    expect(reviewErrorMessage(new ApiError(404, "CLIP_NOT_AVAILABLE", "no preview clip"))).toMatch(/No preview clip/);
  });

  it("leaves service failures with the server's own wording", () => {
    const error = new ApiError(503, "UNAVAILABLE", "Save unavailable");
    expect(reviewErrorMessage(error)).toBe("Save unavailable");
  });

  it("leaves an already readable error untouched", () => {
    const error = new ApiError(403, "REVIEW_FORBIDDEN", "You cannot change this decision.");
    expect(reviewErrorMessage(error)).toBe(error.message);
    expect(friendlyReviewError(error)).toBe(error);
  });
});
