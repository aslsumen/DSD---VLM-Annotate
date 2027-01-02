/**
 * Hand-rolled hash routing. No router library is used.
 *
 * Supported URLs (Design Description v1.2, 6.3, adapted to hash routing):
 *   #/                                           datasets list
 *   #/signin, #/forgot-password, #/invite/:token, #/reset-password/:token  account pages
 *   #/workspace/datasets/:id                               dataset page (videos, searches)
 *   #/workspace/datasets/:id/searches/new                  new search
 *   #/workspace/datasets/:id/searches/:searchId            search status
 *   #/workspace/datasets/:id/searches/:searchId/review     review screen
 *   #/export?dataset=:id                         export view
 *   #/users                                      user management
 *   #/benchmarks                                 admin-only model benchmarks + adapter contract
 *   #/email                                      admin-only email delivery status and test email
 *
 * Old links (`#/projects/:id`, `#/projects/:id/review`) still resolve to the
 * dataset list so a coincidentally equal ID cannot open an unrelated dataset.
 */
import { useSyncExternalStore } from "react";

export interface ParsedPath {
  pathname: string;
  query: URLSearchParams;
}

export type Route =
  | { name: "datasets" }
  | { name: "signin" }
  | { name: "forgot" }
  | { name: "invite"; token: string }
  | { name: "resetPassword"; token: string }
  | { name: "dataset"; datasetId: number }
  | { name: "newSearch"; datasetId: number }
  | { name: "search"; datasetId: number; searchId: number }
  | { name: "review"; datasetId: number; searchId: number }
  | { name: "export"; datasetId: number | null }
  | { name: "users" }
  | { name: "benchmarks" }
  | { name: "email" }
  | { name: "notFound"; pathname: string };

/** Splits `#/datasets/1/searches/2?x=y` into a normalised path and a query. */
export function parseHash(hash: string): ParsedPath {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash;
  const queryIndex = raw.indexOf("?");
  const pathPart = queryIndex === -1 ? raw : raw.slice(0, queryIndex);
  const queryPart = queryIndex === -1 ? "" : raw.slice(queryIndex + 1);

  let pathname = pathPart.trim();
  if (!pathname.startsWith("/")) {
    pathname = `/${pathname}`;
  }
  if (pathname.length > 1 && pathname.endsWith("/")) {
    pathname = pathname.slice(0, -1);
  }
  return { pathname, query: new URLSearchParams(queryPart) };
}

function toPositiveInt(value: string | null | undefined): number | null {
  if (!value || !/^\d+$/.test(value)) {
    return null;
  }
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

/** Maps a raw `location.hash` to a typed route. */
export function parseRoute(hash: string): Route {
  const { pathname, query } = parseHash(hash);
  const segments = pathname.split("/").filter((segment) => segment.length > 0);
  const notFound: Route = { name: "notFound", pathname };

  if (segments.length === 0) {
    return { name: "datasets" };
  }
  const nativeDataset = segments[0] === "workspace" && segments[1] === "datasets";
  const [head, ...rest] = nativeDataset ? segments.slice(1) : segments;

  if (rest.length === 0) {
    if (head === "signin") return { name: "signin" };
    if (head === "forgot-password") return { name: "forgot" };
    if (head === "users") return { name: "users" };
    if (head === "benchmarks") return { name: "benchmarks" };
    if (head === "email") return { name: "email" };
    if (head === "datasets") return { name: "datasets" };
    if (head === "export") return { name: "export", datasetId: toPositiveInt(query.get("dataset")) };
    return notFound;
  }

  if (head === "invite" && rest.length === 1) {
    const token = rest[0];
    return /^[A-Za-z0-9_-]{20,200}$/.test(token) ? { name: "invite", token } : notFound;
  }
  if (head === "reset-password" && rest.length === 1) {
    const token = rest[0];
    return /^[A-Za-z0-9_-]{20,200}$/.test(token)
      ? { name: "resetPassword", token }
      : notFound;
  }

  if (head === "datasets" || head === "projects") {
    const datasetId = toPositiveInt(rest[0]);
    if (datasetId === null) {
      return notFound;
    }
    if (head === "projects") {
      // Project and dataset IDs are independent sequences.
      return rest.length === 1 || (rest.length === 2 && rest[1] === "review") ? { name: "datasets" } : notFound;
    }
    if (rest.length === 1) return nativeDataset ? { name: "dataset", datasetId } : { name: "datasets" };
    if (rest[1] !== "searches") {
      return notFound;
    }
    if (rest.length === 3 && rest[2] === "new") {
      return nativeDataset ? { name: "newSearch", datasetId } : { name: "datasets" };
    }
    const searchId = toPositiveInt(rest[2]);
    if (searchId === null) {
      return notFound;
    }
    if (rest.length === 3) {
      return nativeDataset ? { name: "search", datasetId, searchId } : { name: "datasets" };
    }
    if (rest.length === 4 && rest[3] === "review") {
      return nativeDataset ? { name: "review", datasetId, searchId } : { name: "datasets" };
    }
  }
  return notFound;
}

function subscribeToHash(listener: () => void) {
  window.addEventListener("hashchange", listener);
  return () => window.removeEventListener("hashchange", listener);
}

/** Subscribes to hash changes and returns the parsed route. */
export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribeToHash, () => window.location.hash, () => "");
  return parseRoute(hash);
}

/** Reset the current history entry before mounting another user's workspace. */
export function resetWorkspaceRoute() {
  const route = parseRoute(window.location.hash);
  if (["signin", "invite", "forgot", "resetPassword", "datasets"].includes(route.name)) return;
  window.history.replaceState(window.history.state, "", "#/");
  window.dispatchEvent(new Event("hashchange"));
}

/** Navigates to an in-app path such as `/datasets/1/searches/2/review`. */
export function navigate(path: string): void {
  const target = path.startsWith("/") ? path : `/${path}`;
  window.location.hash = target;
}

/** `href` for use in plain anchors. */
export function href(path: string): string {
  return `#${path.startsWith("/") ? path : `/${path}`}`;
}
