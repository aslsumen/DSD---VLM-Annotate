import { afterEach, describe, expect, it, vi } from "vitest";

import type { Candidate } from "../types";
import { setWorkspaceSession } from "./api";
import { coverCrop, createThumbnailStore, extractClipFrame, thumbnailOffset } from "./thumbnails";

const candidate = (id: number) => ({ id }) as Candidate;
const bounds = (start: number, end: number, from: number, to: number) => ({
  start_seconds: start, end_seconds: end, preview_start_seconds: from, preview_end_seconds: to,
});

/** An extractor whose reads settle when the test says so. */
function manual() {
  const started: number[] = [];
  const pending = new Map<number, { resolve: (url: string) => void; reject: (error: unknown) => void }>();
  const extract = (item: Candidate, signal: AbortSignal) => {
    started.push(item.id);
    return new Promise<string>((resolve, reject) => {
      pending.set(item.id, { resolve, reject });
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
  };
  return { started, pending, extract };
}
const turn = () => new Promise((resolve) => setTimeout(resolve, 0));
const live = () => new AbortController().signal;

describe("thumbnailOffset", () => {
  it("takes the middle of the proposal, relative to the clip", () => {
    expect(thumbnailOffset(bounds(10, 14, 9.5, 14.5))).toBe(2.5);
  });

  it("works for a clip cut at the start of the video", () => {
    expect(thumbnailOffset(bounds(0, 1, 0, 1.5))).toBe(0.5);
  });

  it("stays inside the clip for inconsistent bounds", () => {
    expect(thumbnailOffset(bounds(1, 2, 5, 9))).toBe(0);
    expect(thumbnailOffset(bounds(20, 30, 5, 9))).toBe(4);
    expect(thumbnailOffset(bounds(1, 2, 5, 5))).toBe(0);
  });
});

describe("coverCrop", () => {
  it("trims the sides of a wider frame", () => {
    const crop = coverCrop(2000, 500);
    expect(crop.height).toBeCloseTo(500);
    expect(crop.width).toBeCloseTo(857.14, 1);
    expect(crop.x).toBeCloseTo(571.43, 1);
    expect(crop.y).toBeCloseTo(0);
  });

  it("trims the top and bottom of a portrait frame", () => {
    const crop = coverCrop(720, 1280);
    expect(crop.x).toBeCloseTo(0);
    expect(crop.width).toBeCloseTo(720);
    expect(crop.height).toBeCloseTo(420);
    expect(crop.y).toBeCloseTo(430);
  });
});

describe("createThumbnailStore", () => {
  it("runs at most `concurrency` reads, in request order", async () => {
    const { started, pending, extract } = manual();
    const store = createThumbnailStore(extract, 2);
    const all = [1, 2, 3, 4].map((id) => store.load(candidate(id), live()));
    await turn();
    expect(started).toEqual([1, 2]);
    pending.get(1)!.resolve("data:1");
    await turn();
    expect(started).toEqual([1, 2, 3]);
    pending.get(2)!.resolve("data:2");
    pending.get(3)!.resolve("data:3");
    await turn();
    pending.get(4)!.resolve("data:4");
    await expect(Promise.all(all)).resolves.toEqual(["data:1", "data:2", "data:3", "data:4"]);
  });

  it("caches a picture and does not read it twice", async () => {
    const extract = vi.fn(async () => "data:x");
    const store = createThumbnailStore(extract);
    expect(store.peek(1)).toBeUndefined();
    await store.load(candidate(1), live());
    await expect(store.load(candidate(1), live())).resolves.toBe("data:x");
    expect(store.peek(1)).toBe("data:x");
    expect(extract).toHaveBeenCalledTimes(1);
  });

  it("remembers a failure as the fallback and frees its slot", async () => {
    const extract = vi.fn(async (item: Candidate) => {
      if (item.id === 1) throw new Error("404");
      return "data:ok";
    });
    const store = createThumbnailStore(extract, 1);
    await expect(store.load(candidate(1), live())).resolves.toBeNull();
    await expect(store.load(candidate(1), live())).resolves.toBeNull();
    await expect(store.load(candidate(2), live())).resolves.toBe("data:ok");
    expect(extract).toHaveBeenCalledTimes(2);
  });

  it("never starts a queued read that was canceled", async () => {
    const { started, pending, extract } = manual();
    const store = createThumbnailStore(extract, 1);
    const first = store.load(candidate(1), live());
    const gone = new AbortController();
    const second = store.load(candidate(2), gone.signal);
    const third = store.load(candidate(3), live());
    gone.abort();
    await expect(second).rejects.toMatchObject({ name: "AbortError" });
    pending.get(1)!.resolve("data:1");
    await first;
    await turn();
    expect(started).toEqual([1, 3]);
    pending.get(3)!.resolve("data:3");
    await expect(third).resolves.toBe("data:3");
    expect(store.peek(2)).toBeUndefined();
  });

  it("does not cache a read canceled while running, so it can be retried", async () => {
    const { started, pending, extract } = manual();
    const store = createThumbnailStore(extract, 1);
    const controller = new AbortController();
    const load = store.load(candidate(1), controller.signal);
    await turn();
    controller.abort();
    await expect(load).rejects.toMatchObject({ name: "AbortError" });
    expect(store.peek(1)).toBeUndefined();
    const retry = store.load(candidate(1), live());
    await turn();
    pending.get(1)!.resolve("data:again");
    await expect(retry).resolves.toBe("data:again");
    expect(started).toEqual([1, 1]);
  });

  it("does not cache an abort raised by the session scope", async () => {
    const store = createThumbnailStore(async () => {
      throw new DOMException("Session changed", "AbortError");
    });
    await expect(store.load(candidate(1), live())).rejects.toMatchObject({ name: "AbortError" });
    expect(store.peek(1)).toBeUndefined();
  });

  it("rejects an already canceled request without taking a slot", async () => {
    const extract = vi.fn(async () => "data:x");
    const store = createThumbnailStore(extract, 1);
    await expect(store.load(candidate(1), AbortSignal.abort())).rejects.toMatchObject({ name: "AbortError" });
    await expect(store.load(candidate(2), live())).resolves.toBe("data:x");
    expect(extract).toHaveBeenCalledTimes(1);
  });
});

describe("extractClipFrame", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    setWorkspaceSession("");
  });

  it("reads the protected clip route, marked as a thumbnail read", async () => {
    const fetch = vi.fn(async (_url: string) =>
      new Response(JSON.stringify({ code: "CLIP_NOT_AVAILABLE", message: "none" }), { status: 404 }));
    vi.stubGlobal("fetch", fetch);
    vi.stubGlobal("window", { location: { origin: "http://app.test" } });
    setWorkspaceSession("");
    await expect(extractClipFrame(candidate(12), live())).rejects.toMatchObject({ code: "CLIP_NOT_AVAILABLE" });
    expect(fetch.mock.calls[0][0]).toBe("http://app.test/api/v1/candidates/12/clip?use=thumbnail");
  });
});

describe("page reload", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("starts no clip read while the page is closing, and resumes if it stays", async () => {
    vi.useFakeTimers();
    vi.resetModules();
    const listeners = new Map<string, () => void>();
    const fetch = vi.fn(async () => new Response("{}", { status: 404 }));
    vi.stubGlobal("fetch", fetch);
    vi.stubGlobal("window", {
      location: { origin: "http://app.test" },
      setTimeout: (run: () => void, delay: number) => setTimeout(run, delay),
      addEventListener: (type: string, run: () => void) => listeners.set(type, run),
    });
    const fresh = await import("./thumbnails");
    listeners.get("beforeunload")!();
    await expect(fresh.extractClipFrame(candidate(1), live())).rejects.toMatchObject({ name: "AbortError" });
    expect(fetch).not.toHaveBeenCalled();
    vi.advanceTimersByTime(3_000);
    await expect(fresh.extractClipFrame(candidate(1), live())).rejects.toMatchObject({ status: 404 });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
