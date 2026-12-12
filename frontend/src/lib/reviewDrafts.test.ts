import { describe, expect, it, vi } from "vitest";
import { ReviewDrafts } from "./reviewDrafts";

const draft = { base: null, startText: "1", endText: "2", note: "first" };

describe("ReviewDrafts", () => {
  it.each(["set", "delete", "clear"])("invalidates the submitted draft on %s", action => {
    const store = new ReviewDrafts();
    store.set("a", draft);
    const listener = vi.fn();
    store.subscribe(listener);
    const finish = store.beginMutation("a");
    if (action === "set") store.set("a", { ...draft, note: "second" });
    if (action === "delete") store.delete("a");
    if (action === "clear") store.clear();
    expect(finish(true)).toBe(false);
    expect(listener).toHaveBeenCalledTimes(action === "clear" ? 0 : 1);
  });

  it("observes a changed version without superseding the request", () => {
    const store = new ReviewDrafts();
    store.set("a", draft);
    const finish = store.beginMutation("a");
    store.observe("a", '"1"');
    expect(store.get("a")?.conflict).toBeTruthy();
    expect(finish()).toBe(true);
    expect(finish()).toBe(false);
  });

  it("supersedes only the same key and requests a read for an older success", () => {
    const store = new ReviewDrafts();
    const listener = vi.fn();
    const unsubscribe = store.subscribe(listener);
    const older = store.beginMutation("a");
    const other = store.beginMutation("b");
    const newer = store.beginMutation("a");
    expect(older(true)).toBe(false);
    expect(listener).toHaveBeenCalledWith("a", undefined);
    expect(store.isSaving("a")).toBe(true);
    expect(newer(true)).toBe(true);
    unsubscribe();
    expect(other(true)).toBe(true);
    expect(listener).toHaveBeenCalledTimes(2);
  });
});
