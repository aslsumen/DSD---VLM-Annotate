import { describe, expect, it } from "vitest";
import { moveReviewBound, reviewInterval } from "./reviewBounds";

describe("the interval confirmed by the reviewer", () => {
  it.each([
    ["0", "2.264", 0, 2.264],
    [" ,125 ", "1.800", 0.125, 1.8],
    ["0.001", "0.002", 0.001, 0.002],
    ["1.0000", "3", 1, 3],
  ] as const)("reads both visible fields %s and %s exactly", (a, b, start, end) => {
    expect(reviewInterval(a, b, 3)).toEqual({ start, end });
  });
  it.each([
    ["", "2"], ["1", " "], ["-", "2"], ["0", "Infinity"], ["-0.1", "2"],
    ["1e0", "2"], ["0", "0x2"], ["0.0001", "2"], ["0", "2.1234"],
    ["2", "1"], ["1", "1"], ["0", "3.001"], ["0", "1,2.3"],
  ])("blocks %j to %j without changing the text", (start, end) => {
    expect(reviewInterval(start, end, 3)).toHaveProperty("error");
  });
});

it.each([[2.265, 2.265], [2.2646, 2.264], [2.2641, 2.264], [1.001, 1.001]])(
  "keeps the last selectable millisecond inside duration %s", (duration, last) => {
    expect(moveReviewBound(duration + 1, duration)).toBe(last);
    expect(reviewInterval("0", String(last), duration)).toEqual({ start: 0, end: last });
    expect(reviewInterval("0", (last + 0.001).toFixed(3), duration)).toHaveProperty("error");
  },
);
