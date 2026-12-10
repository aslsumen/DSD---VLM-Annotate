import { describe, expect, it } from "vitest";

import { trappedFocus } from "./focus";

describe("trappedFocus", () => {
  const items = ["field", "cancel", "remove"];

  it("moves to the next or previous element", () => {
    expect(trappedFocus(items, "field", false)).toBe("cancel");
    expect(trappedFocus(items, "cancel", false)).toBe("remove");
    expect(trappedFocus(items, "remove", true)).toBe("cancel");
  });

  it("wraps Shift+Tab from the first element to the last", () => {
    expect(trappedFocus(items, "field", true)).toBe("remove");
  });

  it("wraps Tab from the last element to the first", () => {
    expect(trappedFocus(items, "remove", false)).toBe("field");
  });

  it("brings focus that left the dialog back to one end", () => {
    expect(trappedFocus(items, "background", false)).toBe("field");
    expect(trappedFocus(items, "background", true)).toBe("remove");
    expect(trappedFocus(items, null, false)).toBe("field");
  });

  it("keeps focus on the dialog while every control is disabled", () => {
    expect(trappedFocus([], "cancel", false)).toBe("dialog");
    expect(trappedFocus([], null, true)).toBe("dialog");
  });

  it("stays on a single element", () => {
    expect(trappedFocus(["close"], "close", false)).toBe("close");
    expect(trappedFocus(["close"], "close", true)).toBe("close");
  });
});
