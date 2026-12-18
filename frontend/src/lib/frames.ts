// Frame <-> seconds rule for frame-accurate videos. It mirrors backend/app/frames.py;
// change both together (the property tests on each side pin the same behaviour).
//
// A boundary in seconds names the first frame at or after it: floor(t * fps + 0.5).
// Nearest-frame rounding, because stored seconds are rounded to milliseconds and the
// edge of frame n is therefore up to 0.5 ms away from n / fps. The edge of frame n is
// n / fps. An interval [start, end) holds frames frameAt(start) .. frameAt(end) - 1,
// and the review UI shows that last frame as the end. Frames are numbered from 0.
import type { Video } from "../types";

export interface FrameMode {
  fps: number;
  count: number;
}

export interface FrameRange {
  /** First frame inside the interval. */
  first: number;
  /** Last frame inside the interval (inclusive). */
  last: number;
}

/** Frame mode needs the exact frame index; otherwise the review stays in seconds. */
export function frameModeOf(video: Pick<Video, "fps" | "frame_count"> | null | undefined): FrameMode | null {
  if (!video || video.frame_count == null || !video.fps || video.frame_count < 1) return null;
  return { fps: video.fps, count: video.frame_count };
}

export function frameAt(seconds: number, fps: number): number {
  return Math.floor(seconds * fps + 0.5 + 1e-9);
}

/** Seconds as stored (three decimals) for the leading edge of a frame. */
export function frameEdge(frame: number, fps: number): number {
  return Number((frame / fps).toFixed(3));
}

/** The frame on screen when the playhead is at `time` (frames are [n/fps, (n+1)/fps)). */
export function frameShown(time: number, fps: number): number {
  return Math.floor(time * fps + 1e-6);
}

/** Frame shown for a requestVideoFrameCallback media time (the frame's own timestamp). */
export function frameOfMediaTime(mediaTime: number, fps: number): number {
  return Math.floor(mediaTime * fps + 0.5);
}

/** Seeking to a frame's centre keeps the browser from showing its neighbour. */
export function seekTimeOf(frame: number, fps: number): number {
  return (frame + 0.5) / fps;
}

export function clampFrame(frame: number, mode: FrameMode): number {
  return Math.min(mode.count - 1, Math.max(0, frame));
}

/** Frames of a seconds interval, clamped to the video; always at least one frame. */
export function frameRange(start: number, end: number, mode: FrameMode): FrameRange {
  const first = clampFrame(frameAt(start, mode.fps), mode);
  const last = clampFrame(frameAt(end, mode.fps) - 1, mode);
  return { first, last: Math.max(first, last) };
}

/** Stored seconds for a frame range: [edge of first, edge after last). */
export function rangeSeconds(range: FrameRange, mode: FrameMode): { start: number; end: number } {
  return { start: frameEdge(range.first, mode.fps), end: frameEdge(range.last + 1, mode.fps) };
}

/** A frame number typed by the reviewer: a whole number inside the video. */
export function parseFrame(text: string, mode: FrameMode): number | null {
  const trimmed = text.trim();
  if (!/^\d{1,9}$/.test(trimmed)) return null;
  const frame = Number(trimmed);
  return frame < mode.count ? frame : null;
}

export function frameInterval(
  startText: string,
  endText: string,
  mode: FrameMode,
): FrameRange | { error: string } {
  const first = parseFrame(startText, mode);
  const last = parseFrame(endText, mode);
  if (first === null || last === null) {
    return { error: `Enter whole frame numbers from 0 to ${mode.count - 1}.` };
  }
  if (last < first) return { error: "The end frame can't be before the start frame." };
  return { first, last };
}

/** Move one bound to `frame`, keeping at least one frame between start and end. */
export function moveFrameBound(
  which: "start" | "end",
  frame: number,
  current: FrameRange,
  mode: FrameMode,
): FrameRange {
  const target = clampFrame(Math.round(frame), mode);
  if (which === "start") {
    return { first: target, last: Math.max(current.last, target) };
  }
  return { first: Math.min(current.first, target), last: target };
}

export function frameCountLabel(range: FrameRange, mode: FrameMode): string {
  const frames = range.last - range.first + 1;
  return `${frames} ${frames === 1 ? "frame" : "frames"} · ${(frames / mode.fps).toFixed(2)} s`;
}

export type FrameAction = "step" | "setStart" | "setEnd";

/**
 * Frame keys, matched by physical key (`code`): Shift+"," types "<" and "[" needs AltGr
 * on some layouts, so `key` is no use. The arrows only count while the <video> has focus,
 * where the browser would otherwise skip 5 s.
 */
export function frameKeyAction(
  event: { code: string; key: string; shiftKey: boolean },
  onVideo: boolean,
): { kind: FrameAction; delta: number } | null {
  const big = event.shiftKey ? 10 : 1;
  if (event.code === "Comma") return { kind: "step", delta: -big };
  if (event.code === "Period") return { kind: "step", delta: big };
  if (event.code === "BracketLeft") return { kind: "setStart", delta: 0 };
  if (event.code === "BracketRight") return { kind: "setEnd", delta: 0 };
  if (onVideo && event.key === "ArrowLeft") return { kind: "step", delta: -big };
  if (onVideo && event.key === "ArrowRight") return { kind: "step", delta: big };
  return null;
}

export type BoundsUnit = "frames" | "seconds";

/**
 * Draft texts for a bounds editor switched to `unit`, from a valid interval: whole frame
 * numbers (end = last included frame) or the interval's seconds. The frames come from the
 * server's snapping rule, so a round trip through seconds never moves a bound.
 */
export function boundsTexts(
  unit: BoundsUnit,
  interval: { start: number; end: number },
  mode: FrameMode,
): { startText: string; endText: string } {
  if (unit === "seconds") return { startText: String(interval.start), endText: String(interval.end) };
  const range = frameRange(interval.start, interval.end, mode);
  return { startText: String(range.first), endText: String(range.last) };
}
