/**
 * Candidate thumbnails (REV-1, QA-002). `GET /candidates/{id}/thumbnail` returns one
 * small JPEG from the middle of the model proposal. The route needs the bearer
 * token, so the picture is fetched and kept as a data URL for the life of the review
 * screen. Rows request one only while on screen, a few at a time. A row that cannot
 * get one keeps its time placeholder.
 */
import type { Candidate } from "../types";
import { candidateThumbnailUrl, fetchMedia } from "./api";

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

/** Data URLs need no release, unlike object URLs, and a 320 px JPEG stays small. */
async function toDataUrl(blob: Blob): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = "";
  for (let index = 0; index < bytes.length; index += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 0x8000));
  }
  return `data:${blob.type};base64,${btoa(binary)}`;
}

export async function fetchThumbnail(candidate: Candidate, signal: AbortSignal): Promise<string> {
  if (pageLeaving) throw new DOMException("Page closing", "AbortError");
  const blob = await fetchMedia(candidateThumbnailUrl(candidate.id), signal);
  if (!blob.type.startsWith("image/")) throw new Error("The thumbnail is not an image.");
  return toDataUrl(blob);
}

export interface ThumbnailStore {
  /** Data URL, `null` after a failure, `undefined` when never loaded. */
  peek: (id: number) => string | null | undefined;
  load: (candidate: Candidate, signal: AbortSignal) => Promise<string | null>;
}

/**
 * Bounded queue and cache. One store lives as long as the review screen, so
 * pictures never outlive the session that was allowed to read them. Each read
 * runs ffmpeg on the server, hence the small number of concurrent reads.
 */
export function createThumbnailStore(
  extract: (candidate: Candidate, signal: AbortSignal) => Promise<string> = fetchThumbnail,
  concurrency = 4,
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
        // The extractor may finish after the row was canceled (for instance while converting
        // the bytes): a canceled picture stays out of the cache, like any canceled read.
        signal.throwIfAborted();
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
