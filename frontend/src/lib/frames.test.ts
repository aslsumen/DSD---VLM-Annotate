import { describe, expect, it } from "vitest";
import {
  boundsTexts, frameAt, frameCountLabel, frameEdge, frameInterval, frameKeyAction, frameModeOf, frameOfMediaTime, frameRange,
  frameShown, moveFrameBound, parseFrame, rangeSeconds, seekTimeOf,
} from "./frames";

const RATES = [12, 24000 / 1001, 24, 25, 30000 / 1001, 30, 50, 60000 / 1001, 60];
const THREE_HOURS = 3 * 3600;
const mode = { fps: 24000 / 1001, count: 1000 };

describe("the seconds <-> frame rule (same as backend/app/frames.py)", () => {
  it.each(RATES)("maps every stored edge back to its frame at %s fps", (fps) => {
    const total = Math.floor(THREE_HOURS * fps);
    for (let n = 0; n < total; n++) {
      if (frameAt(frameEdge(n, fps), fps) !== n) throw new Error(`frame ${n} at ${fps} fps`);
    }
  });

  it.each(RATES)("snapping is idempotent at %s fps", (fps) => {
    const total = Math.floor(THREE_HOURS * fps);
    for (let n = 0; n < total - 3; n += 7) {
      const start = frameEdge(n, fps);
      const end = frameEdge(n + 3, fps);
      const again = rangeSeconds(frameRange(start, end, { fps, count: total }), { fps, count: total });
      if (again.start !== start || again.end !== end) throw new Error(`frame ${n} at ${fps} fps`);
    }
  });

  it("rounds half a frame up, like the backend (not to even)", () => {
    expect([0.05, 0.25, 0.35].map((t) => frameAt(t, 10))).toEqual([1, 3, 4]);
  });

  it("agrees with the backend on reference values", () => {
    // Pinned from backend/app/frames.py: frame_edge(1000, 24000/1001) == 41.708.
    expect(frameEdge(1000, 24000 / 1001)).toBe(41.708);
    expect(frameEdge(1122, 24000 / 1001)).toBe(46.797);
    expect(frameAt(41.708, 24000 / 1001)).toBe(1000);
    expect(frameAt(0.5, 25)).toBe(13);
    expect(frameAt(0.5, 24000 / 1001)).toBe(12);
  });
});

describe("frame ranges", () => {
  it("shows the end as the last included frame", () => {
    const range = frameRange(frameEdge(10, 25), frameEdge(15, 25), { fps: 25, count: 100 });
    expect(range).toEqual({ first: 10, last: 14 });
    expect(rangeSeconds(range, { fps: 25, count: 100 })).toEqual({ start: 0.4, end: 0.6 });
  });

  it("clamps to the video and keeps at least one frame", () => {
    expect(frameRange(3, 1e6, { fps: 25, count: 100 })).toEqual({ first: 75, last: 99 });
    expect(frameRange(2, 2.001, { fps: 25, count: 100 })).toEqual({ first: 50, last: 50 });
  });

  it("an untouched model proposal is the same frames after snapping", () => {
    // 0.5 s grid proposals are not on frame edges at 23.976 fps ...
    const proposal = { start: 62.5, end: 64.5 };
    const range = frameRange(proposal.start, proposal.end, { fps: mode.fps, count: 100000 });
    expect(frameEdge(range.first, mode.fps)).not.toBe(proposal.start);
    // ... but snapping them is a no-op in frame space.
    const snapped = rangeSeconds(range, { fps: mode.fps, count: 100000 });
    expect(frameRange(snapped.start, snapped.end, { fps: mode.fps, count: 100000 })).toEqual(range);
  });

  it("moves a bound without crossing the other one", () => {
    const current = { first: 10, last: 20 };
    expect(moveFrameBound("start", 15, current, mode)).toEqual({ first: 15, last: 20 });
    expect(moveFrameBound("start", 30, current, mode)).toEqual({ first: 30, last: 30 });
    expect(moveFrameBound("end", 5, current, mode)).toEqual({ first: 5, last: 5 });
    expect(moveFrameBound("end", 5000, current, mode)).toEqual({ first: 10, last: 999 });
    expect(moveFrameBound("start", -4, current, mode)).toEqual({ first: 0, last: 20 });
  });
});

describe("what is shown for a playhead position", () => {
  it("seeking to a frame centre shows that frame, never its neighbour", () => {
    for (const fps of RATES) {
      for (const n of [0, 1, 5, 1234, 80000]) {
        expect(frameShown(seekTimeOf(n, fps), fps)).toBe(n);
        expect(frameOfMediaTime(n / fps, fps)).toBe(n);
      }
    }
  });
});

describe("typed frame numbers", () => {
  it.each([["0", 0], [" 12 ", 12], ["999", 999], ["007", 7]] as const)("reads %j", (text, frame) => {
    expect(parseFrame(text, mode)).toBe(frame);
  });
  it.each(["", "-1", "1.5", "1e2", "1000", "abc", "0x10", "1,5", "99999999999"])("rejects %j", (text) => {
    expect(parseFrame(text, mode)).toBeNull();
  });
  it("needs the end on or after the start", () => {
    expect(frameInterval("5", "5", mode)).toEqual({ first: 5, last: 5 });
    expect(frameInterval("6", "5", mode)).toHaveProperty("error");
    expect(frameInterval("", "5", mode)).toHaveProperty("error");
  });
});

it("labels the length in frames and seconds", () => {
  expect(frameCountLabel({ first: 0, last: 121 }, { fps: 30, count: 1000 })).toBe("122 frames · 4.07 s");
  expect(frameCountLabel({ first: 4, last: 4 }, { fps: 25, count: 1000 })).toBe("1 frame · 0.04 s");
});

describe("frame mode needs the frame index", () => {
  it("is off for videos probed before it existed", () => {
    expect(frameModeOf({ fps: 25, frame_count: null })).toBeNull();
    expect(frameModeOf({ fps: null, frame_count: 100 })).toBeNull();
    expect(frameModeOf({ fps: 25, frame_count: 100 })).toEqual({ fps: 25, count: 100 });
    expect(frameModeOf(null)).toBeNull();
  });
});

it("matches the Python implementation on its own output", async () => {
  // Rows come from backend/app/frames.py: [fps, frame, frame_edge, seconds, frame_at(seconds)].
  const { default: fixture } = await import("./frames.fixture.json");
  for (const [fps, frame, edge, seconds, at] of fixture.rows as number[][]) {
    expect([frameEdge(frame, fps), frameAt(seconds, fps)]).toEqual([edge, at]);
  }
});

describe("frame keys", () => {
  const press = (code: string, key: string, shiftKey = false, onVideo = false) =>
    frameKeyAction({ code, key, shiftKey }, onVideo);

  it("steps by one frame, ten with Shift, by physical key", () => {
    expect(press("Comma", ",")).toEqual({ kind: "step", delta: -1 });
    expect(press("Period", ".")).toEqual({ kind: "step", delta: 1 });
    // Shift+"," reports key "<": only the code identifies it.
    expect(press("Comma", "<", true)).toEqual({ kind: "step", delta: -10 });
    expect(press("Period", ">", true)).toEqual({ kind: "step", delta: 10 });
  });

  it("sets the bounds from the bracket keys on any layout", () => {
    // On a German layout the same physical keys type "ü" and "+", and "[" needs AltGr.
    expect(press("BracketLeft", "ü")).toEqual({ kind: "setStart", delta: 0 });
    expect(press("BracketRight", "+")).toEqual({ kind: "setEnd", delta: 0 });
  });

  it("takes over the arrows only while the video has focus", () => {
    expect(press("ArrowLeft", "ArrowLeft")).toBeNull();
    expect(press("ArrowRight", "ArrowRight", true, true)).toEqual({ kind: "step", delta: 10 });
    expect(press("ArrowLeft", "ArrowLeft", false, true)).toEqual({ kind: "step", delta: -1 });
  });

  it("ignores the existing shortcuts", () => {
    for (const [code, key] of [["KeyA", "a"], ["KeyR", "r"], ["Space", " "], ["ArrowDown", "ArrowDown"]]) {
      expect(press(code, key)).toBeNull();
    }
  });
});

describe("switching the bounds unit", () => {
  const m = { fps: 25, count: 1000 };
  it("carries an edit across without moving a bound", () => {
    const frames = boundsTexts("frames", { start: 0.5, end: 1.9 }, m);
    expect(frames).toEqual({ startText: "13", endText: "47" });
    const seconds = boundsTexts("seconds", rangeSeconds({ first: 13, last: 47 }, m), m);
    expect(seconds).toEqual({ startText: "0.52", endText: "1.92" });
    expect(boundsTexts("frames", { start: 0.52, end: 1.92 }, m)).toEqual(frames);
  });
  it("an untouched proposal keeps its frames in both units", () => {
    const proposal = { start: 62.5, end: 64.5 };
    const before = frameRange(proposal.start, proposal.end, m);
    const texts = boundsTexts("seconds", proposal, m);
    expect(frameRange(Number(texts.startText), Number(texts.endText), m)).toEqual(before);
  });
});
