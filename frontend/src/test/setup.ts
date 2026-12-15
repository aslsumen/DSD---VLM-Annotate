import { beforeEach, vi } from "vitest";

/**
 * Unit tests run in Node, whose browser-like globals change with its version: Node 26 has
 * `navigator.locks`, Node 22 (the CI version) does not, so the same test could take another
 * code path on another machine. Every test therefore starts with an empty `navigator`, whatever
 * the Node version. A test that needs Web Locks (or another navigator API) stubs its own fake.
 */
beforeEach(() => {
  vi.stubGlobal("navigator", {});
});
