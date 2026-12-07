/**
 * Candidate thumbnails (REV-1, QA-002). The API has no frame route, so the frame
 * is decoded in the browser from the protected preview clip. Rows request one only
 * while on screen, a few at a time. A row that cannot get one keeps its placeholder.
 */
import type { Candidate } from "../types";
import { candidateClipUrl, fetchMedia } from "./api";

/** Rendered at twice the 72×42 CSS slot for dense screens. */
export const THUMBNAIL_WIDTH = 144;
export const THUMBNAIL_HEIGHT = 84;
const DECODE_TIMEOUT_MS = 10_000;

// A reload frees queue slots as it cuts reads, and WebKit reports a page error for
// each read started on a closing page. `beforeunload` is the earliest signal: it
// precedes the cuts. The pause lapses in case the navigation does not happen.
let pageLeaving = false;
if (typeof window !== "undefined") {
  window.addEventListener("beforeunload", () => {
    pageLeaving = true;
    window.setTimeout(() => { pageLeaving = false; }, 3_000);
  });
}

/**
 * Representative instant, in seconds from the start of the preview clip: the
 * middle of the model proposal. The clip is cut around the proposal, so corrected
 * bounds do not change the picture.
 */
export function thumbnailOffset(
  candidate: Pick<Candidate, "start_seconds" | "end_seconds" | "preview_start_seconds" | "preview_end_seconds">,
): number {
  const middle = (candidate.start_seconds + candidate.end_seconds) / 2 - candidate.preview_start_seconds;
  const length = candidate.preview_end_seconds - candidate.preview_start_seconds;
  return Math.min(Math.max(0, middle), Math.max(0, length));
}

/** Source rectangle that fills the thumbnail without stretching the frame. */
export function coverCrop(width: number, height: number) {
  const scale = Math.max(THUMBNAIL_WIDTH / width, THUMBNAIL_HEIGHT / height);
  const w = THUMBNAIL_WIDTH / scale;
  const h = THUMBNAIL_HEIGHT / scale;
  return { x: (width - w) / 2, y: (height - h) / 2, width: w, height: h };
}

function decodeFrame(blob: Blob, offset: number, signal: AbortSignal): Promise<string> {
  signal.throwIfAborted();
  const url = URL.createObjectURL(blob);
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  let timer = 0;
  let abort = () => {};
  return new Promise<string>((resolve, reject) => {
    const fail = () => reject(new Error("The preview clip could not be decoded."));
    abort = () => reject(signal.reason);
    timer = window.setTimeout(fail, DECODE_TIMEOUT_MS);
    signal.addEventListener("abort", abort, { once: true });
    video.onerror = fail;
    video.onloadeddata = () => {
      video.onloadeddata = null;
      // Seeking to the current position fires no event, hence the small floor.
      const last = Number.isFinite(video.duration) ? Math.max(0.01, video.duration - 0.05) : offset;
      video.currentTime = Math.min(Math.max(0.01, offset), last);
    };
    video.onseeked = () => {
      try {
        if (!video.videoWidth || !video.videoHeight) return fail();
        const canvas = document.createElement("canvas");
        canvas.width = THUMBNAIL_WIDTH;
        canvas.height = THUMBNAIL_HEIGHT;
        const context = canvas.getContext("2d");
        if (!context) return fail();
        const crop = coverCrop(video.videoWidth, video.videoHeight);
        context.drawImage(video, crop.x, crop.y, crop.width, crop.height, 0, 0, canvas.width, canvas.height);
        resolve(canvas.toDataURL("image/jpeg", 0.72));
      } catch (error) {
        reject(error);
      }
    };
    video.src = url;
    video.load();
  }).finally(() => {
    window.clearTimeout(timer);
    signal.removeEventListener("abort", abort);
    video.onerror = video.onloadeddata = video.onseeked = null;
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  });
}

export async function extractClipFrame(candidate: Candidate, signal: AbortSignal): Promise<string> {
  if (pageLeaving) throw new DOMException("Page closing", "AbortError");
  // The query tells thumbnail reads apart from playback; the server ignores it.
  const blob = await fetchMedia(`${candidateClipUrl(candidate.id)}?use=thumbnail`, signal);
  return decodeFrame(blob, thumbnailOffset(candidate), signal);
}

export interface ThumbnailStore {
  /** Data URL, `null` after a failure, `undefined` when never loaded. */
  peek: (id: number) => string | null | undefined;
  load: (candidate: Candidate, signal: AbortSignal) => Promise<string | null>;
}

/**
 * Bounded queue and cache. One store lives as long as the review screen, so
 * pictures never outlive the session that was allowed to read them.
 */
export function createThumbnailStore(
  extract: (candidate: Candidate, signal: AbortSignal) => Promise<string> = extractClipFrame,
  concurrency = 2,
): ThumbnailStore {
  const cache = new Map<number, string | null>();
  const waiting: (() => void)[] = [];
  let running = 0;

  function slot(signal: AbortSignal): Promise<void> {
    signal.throwIfAborted();
    if (running < concurrency) {
      running += 1;
      return Promise.resolve();
    }
    return new Promise((resolve, reject) => {
      const start = () => {
        signal.removeEventListener("abort", cancel);
        running += 1;
        resolve();
      };
      const cancel = () => {
        waiting.splice(waiting.indexOf(start), 1);
        reject(signal.reason);
      };
      signal.addEventListener("abort", cancel, { once: true });
      waiting.push(start);
    });
  }

  return {
    peek: (id) => cache.get(id),
    async load(candidate, signal) {
      const cached = cache.get(candidate.id);
      if (cached !== undefined) return cached;
      await slot(signal);
      try {
        signal.throwIfAborted();
        const url = await extract(candidate, signal);
        cache.set(candidate.id, url);
        return url;
      } catch (error) {
        // A canceled read (scrolled away, session change) may be tried again.
        if (signal.aborted || (error as Error | null)?.name === "AbortError") throw error;
        cache.set(candidate.id, null);
        return null;
      } finally {
        running -= 1;
        waiting.shift()?.();
      }
    },
  };
}
