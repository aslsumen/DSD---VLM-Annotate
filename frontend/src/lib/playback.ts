/**
 * Playback synchronization rules for the full-video reviewer.
 *
 * The full source stays mounted so a reviewer can inspect footage before and
 * after the selected interval.  The explicit scope decides whether playback
 * is bounded by the selected interval or runs through the whole context.
 * Pure helpers keep this state testable without a browser video element.
 */

export type PlayScope = "interval" | "context";

/** A timeupdate may arrive a few milliseconds late; treat this as the end edge. */
export const INTERVAL_END_GUARD_SECONDS = 0.04;

export interface PlaybackWindow {
  start: number;
  end: number;
}

export function normalisePlayScope(value: string | null | undefined): PlayScope {
  return value === "context" ? "context" : "interval";
}

/** Where pressing Play should begin for the chosen scope. */
export function playbackStart(currentTime: number, window: PlaybackWindow | null, scope: PlayScope): number {
  if (scope === "context" || !window || window.end <= window.start) return Math.max(0, currentTime);
  const endEdge = window.end - INTERVAL_END_GUARD_SECONDS;
  if (currentTime < window.start || currentTime >= endEdge) return window.start;
  return currentTime;
}

/**
 * The target time when the selected-interval guard fires, or null to keep playing.
 * At the end edge playback stops and rewinds to the start; the caller pauses the
 * element explicitly, so playback can never bleed into footage after end_seconds.
 */
export function intervalEndTarget(
  currentTime: number,
  window: PlaybackWindow | null,
  guard = INTERVAL_END_GUARD_SECONDS,
): number | null {
  if (!window || window.end <= window.start) return null;
  if (currentTime >= window.end - guard) return window.start;
  if (currentTime < window.start - guard) return window.start;
  return null;
}
