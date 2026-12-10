import { afterEach, describe, expect, it, vi } from "vitest";

import type { Candidate } from "../types";
import { setWorkspaceSession } from "./api";
import { createThumbnailStore, fetchThumbnail } from "./thumbnails";

const candidate = (id: number) => ({ id }) as Candidate;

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

  it("does not cache a picture that arrives after its read was canceled", async () => {
    const controller = new AbortController();
    // The extractor ignores the signal, as a byte conversion past the last abort check does.
    let finish!: (url: string) => void;
    const extract = vi.fn(() => new Promise<string>((resolve) => { finish = resolve; }));
    const store = createThumbnailStore(extract, 1);
    const load = store.load(candidate(1), controller.signal);
    await turn();
    controller.abort();
    finish("data:late");
    await expect(load).rejects.toMatchObject({ name: "AbortError" });
    expect(store.peek(1)).toBeUndefined();
    // The slot is freed and a new read is made.
    extract.mockResolvedValueOnce("data:again");
    await expect(store.load(candidate(1), live())).resolves.toBe("data:again");
    expect(extract).toHaveBeenCalledTimes(2);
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

describe("fetchThumbnail", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    setWorkspaceSession("");
  });

  function serve(response: () => Response) {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => response());
    vi.stubGlobal("fetch", fetch);
    vi.stubGlobal("window", { location: { origin: "http://app.test" } });
    return fetch;
  }
  const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0xff, 0xd9]);

  // The bearer header itself is covered with the other protected media in sessionLifecycle.test.ts.
  it("reads the protected thumbnail route", async () => {
    const fetch = serve(() => new Response(jpeg, { headers: { "Content-Type": "image/jpeg" } }));
    await fetchThumbnail(candidate(12), live());
    expect(fetch.mock.calls[0][0]).toBe("http://app.test/api/v1/candidates/12/thumbnail");
  });

  it("returns the JPEG as a data URL, byte for byte", async () => {
    serve(() => new Response(jpeg, { headers: { "Content-Type": "image/jpeg" } }));
    const url = await fetchThumbnail(candidate(1), live());
    expect(url.startsWith("data:image/jpeg;base64,")).toBe(true);
    expect(Uint8Array.from(atob(url.split(",")[1]), (c) => c.charCodeAt(0))).toEqual(jpeg);
  });

  it("encodes pictures larger than one conversion chunk", async () => {
    const big = Uint8Array.from({ length: 100_000 }, (_, i) => i % 251);
    serve(() => new Response(big, { headers: { "Content-Type": "image/jpeg" } }));
    const url = await fetchThumbnail(candidate(1), live());
    expect(Uint8Array.from(atob(url.split(",")[1]), (c) => c.charCodeAt(0))).toEqual(big);
  });

  it("reports a frame the server could not extract", async () => {
    serve(() => new Response(JSON.stringify({ code: "THUMBNAIL_NOT_AVAILABLE", message: "none" }), { status: 404 }));
    await expect(fetchThumbnail(candidate(1), live())).rejects.toMatchObject({ code: "THUMBNAIL_NOT_AVAILABLE" });
  });

  it("refuses a response that is not an image", async () => {
    serve(() => new Response("<html></html>", { headers: { "Content-Type": "text/html" } }));
    await expect(fetchThumbnail(candidate(1), live())).rejects.toThrow("not an image");
  });

  it("falls back to the placeholder through the store when the route fails", async () => {
    serve(() => new Response(JSON.stringify({ code: "THUMBNAIL_NOT_AVAILABLE", message: "none" }), { status: 404 }));
    await expect(createThumbnailStore().load(candidate(1), live())).resolves.toBeNull();
  });
});

describe("page reload", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("starts no thumbnail read while the page is closing, and resumes if it stays", async () => {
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
    await expect(fresh.fetchThumbnail(candidate(1), live())).rejects.toMatchObject({ name: "AbortError" });
    expect(fetch).not.toHaveBeenCalled();
    vi.advanceTimersByTime(3_000);
    await expect(fresh.fetchThumbnail(candidate(1), live())).rejects.toMatchObject({ status: 404 });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
