/**
 * Typed client for the VLM Annotate FastAPI service.
 *
 * All requests are relative (`/api/v1/...`): Vite proxies them in development
 * and the FastAPI process serves the built app in production. Errors are always
 * raised as `ApiError` carrying the server's `code`, `message` and `details`.
 */
import type {
  Dataset,
  Search,
  SearchDetail,
  SearchInput,
  AdaptersResponse,
  Annotation,
  AnnotationInput,
  Candidate,
  DatasetExport,
  DatasetMember,
  ExportCreated,
  Health,
  InvitationCreated,
  Job,
  LoginResponse,
  PromptRefineInput,
  PromptRefineResult,
  User,
  UserRole,
  Video,
} from "../types";
import type { ApiErrorBody } from "../types";
import { isRotationOf, whileUploading } from "./sessionRefresh";

export const API_BASE = "/api/v1";
// Holds the session token returned by POST /auth/login (or a deployment-wide
// VLM_API_TOKEN in older setups). Sent as `Authorization: Bearer <token>`.
export const TOKEN_STORAGE_KEY = "vlm-annotate.api-token";
/** `expires_at` of the stored session token (ISO 8601), so expiry survives a reload. */
export const SESSION_EXPIRY_KEY = "vlm-annotate.session-expires-at";
/** Largest `limit` accepted by `GET /searches/{id}/candidates`; larger searches are read with `offset`. */
export const CANDIDATE_PAGE_LIMIT = 1000;
/** Full reads of a candidate list that keeps changing before the client reports it. */
export const CANDIDATE_READ_ATTEMPTS = 3;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown> | null;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }

  get isUnauthenticated(): boolean {
    return this.status === 401;
  }
}

// --------------------------------------------------------------------------- //
// Bearer token (runtime setting, persisted in localStorage)
// --------------------------------------------------------------------------- //

function localStorageOrNull(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function getStoredToken(): string {
  try {
    return localStorageOrNull()?.getItem(TOKEN_STORAGE_KEY) ?? "";
  } catch {
    return "";
  }
}

/**
 * Stores the bearer token and, when known, its expiry. A token stored without
 * an expiry (or cleared) drops any expiry left by the previous token.
 */
export function storeToken(token: string, expiresAt?: string): void {
  const store = localStorageOrNull();
  if (!store) {
    if (token) throw new Error("Browser storage is unavailable. Enable it to sign in.");
    return;
  }
  const trimmed = token.trim();
  // Write the expiry first: other tabs react to the token key.
  if (trimmed && expiresAt) store.setItem(SESSION_EXPIRY_KEY, expiresAt);
  else store.removeItem(SESSION_EXPIRY_KEY);
  if (trimmed) {
    store.setItem(TOKEN_STORAGE_KEY, trimmed);
  } else {
    store.removeItem(TOKEN_STORAGE_KEY);
  }
}

/** Expiry of the stored session in epoch milliseconds, or null when unknown. */
export function getStoredExpiry(): number | null {
  try {
    const value = localStorageOrNull()?.getItem(SESSION_EXPIRY_KEY);
    const time = value ? Date.parse(value) : Number.NaN;
    return Number.isFinite(time) ? time : null;
  } catch {
    return null;
  }
}

// --------------------------------------------------------------------------- //
// Fetch plumbing
// --------------------------------------------------------------------------- //

interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /** Explicit authentication for bootstrap, sign-out and anonymous endpoints. */
  token?: string;
  expectedStatus?: number;
  /** Set on the single retry after a token rotation. */
  rotated?: boolean;
  /** Sees the raw response (headers) before its body is read. */
  onResponse?: (response: Response) => void;
  /** Sees the headers of a successful response, after its body is read. */
  onHeaders?: (headers: Headers) => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

// Protected pages share a cancellation scope. Explicit auth calls have their own
// lifetime so logout can revoke the captured token after protected requests stop.
let workspace: { token: string | null; controller: AbortController } | undefined;

export function setWorkspaceSession(token: string | null): AbortSignal {
  workspace?.controller.abort();
  const controller = new AbortController();
  workspace = { token, controller };
  if (token === null) controller.abort();
  return controller.signal;
}

function workspaceRequest(signal?: AbortSignal): { token: string; signal?: AbortSignal } {
  if (workspace?.token) followStoredRotation(workspace.token);
  const scope = workspace;
  if (!scope) return { token: getStoredToken(), signal };
  scope.controller.signal.throwIfAborted();
  const token = scope.token ?? "";
  // Storage events are asynchronous. Never send a different tab's token from
  // a view that still belongs to the previous principal.
  assertWorkspaceToken(token);
  return { token, signal: signal ? AbortSignal.any([scope.controller.signal, signal]) : scope.controller.signal };
}

function assertWorkspaceToken(token: string): void {
  if (!workspace) return;
  if (token) followStoredRotation(token);
  if (latestToken(token) !== getStoredToken()) throw new DOMException("Session changed", "AbortError");
}

// --------------------------------------------------------------------------- //
// Token rotation (POST /auth/refresh)
// --------------------------------------------------------------------------- //

// A refresh revokes the old token at once, so requests still carrying it get a
// 401. Rotation is not a change of principal: the workspace keeps its requests,
// and a request rejected with a rotated token is sent again with its successor.
// Never pruned: about one entry per 12 h session per tab, cleared on reload.
const successors = new Map<string, string>();
let rotation: { from: string; settled: Promise<void> } | null = null;

/** Follows completed rotations from `token` to the newest token of the same session. */
function latestToken(token: string): string {
  let current = token;
  for (let hop = 0; hop < 16; hop += 1) {
    const next = successors.get(current);
    if (next === undefined) break;
    current = next;
  }
  return current;
}

/**
 * Starts rotating the workspace token `from`. Call the returned function once
 * with the new token after storing it, or with null when the refresh failed.
 * Until then, requests rejected with `from` wait for the outcome.
 */
export function beginTokenRotation(from: string): (to: string | null) => void {
  let settle!: () => void;
  const current = { from, settled: new Promise<void>((resolve) => { settle = resolve; }) };
  rotation = current;
  let done = false;
  return (to) => {
    if (done) return;
    done = true;
    if (to) adoptTokenRotation(from, to);
    if (rotation === current) rotation = null;
    settle();
  };
}

/** Records that the session moved from `from` to `to`, and moves the workspace along. */
export function adoptTokenRotation(from: string, to: string): void {
  if (from === to) return;
  successors.set(from, to);
  if (workspace?.token === from) workspace = { ...workspace, token: to };
}

/** Another tab may have rotated this session: follow its recorded rotation, never another account. */
function followStoredRotation(token: string): void {
  const latest = latestToken(token);
  const stored = getStoredToken();
  if (stored && latest !== stored && isRotationOf(latest, stored)) adoptTokenRotation(latest, stored);
}

/** The token to retry a request rejected with `token`, if that token was (or is being) rotated. */
async function rotatedToken(token: string, signal?: AbortSignal): Promise<string | null> {
  const pending = rotation;
  if (!successors.has(token) && pending?.from === token) {
    await new Promise<void>((resolve) => {
      if (signal?.aborted) return resolve();
      signal?.addEventListener("abort", () => resolve(), { once: true });
      void pending.settled.then(resolve);
    });
  }
  followStoredRotation(token);
  const next = latestToken(token);
  return next !== token && next === getStoredToken() ? next : null;
}

let sessionUnauthorized: ((token: string) => void) | undefined;

/**
 * Called once per rejected current token. The listener recovers the session:
 * it should start a refresh at once (beginTokenRotation) so the rejected
 * requests wait for it, and sign out only if the refresh fails.
 */
export function watchSessionUnauthorized(listener: (token: string) => void): () => void {
  sessionUnauthorized = listener;
  return () => {
    if (sessionUnauthorized === listener) sessionUnauthorized = undefined;
  };
}

let uploadPreparation: (() => Promise<void>) | undefined;

/**
 * Runs `prepare` before each video upload. The server checks an upload's token only after
 * its whole body, so the session uses this to start a long upload with a fresh token.
 */
export function prepareUploads(prepare: () => Promise<void>): () => void {
  uploadPreparation = prepare;
  return () => {
    if (uploadPreparation === prepare) uploadPreparation = undefined;
  };
}

/**
 * An upload abandoned because its workspace closed or its session ended is cancelled, whether
 * it was still waiting to start (for a refresh, or to read its token) or already sending.
 */
function cancelledUpload(failure: unknown): never {
  if ((failure as Error | null)?.name === "AbortError") {
    throw new ApiError(0, "UPLOAD_ABORTED", "The upload was cancelled.");
  }
  throw failure;
}

function reportUnauthorized(status: number, token: string): void {
  // A refresh of this token is already running; its outcome decides for every waiting request.
  if (status === 401 && token && token === getStoredToken() && rotation?.from !== token) {
    sessionUnauthorized?.(token);
  }
}

/**
 * Handles a 401 on a workspace request: lets the session recover, then returns
 * the token to send the request again with, or null when it must fail.
 */
async function recoverUnauthorized(token: string, retried: boolean, signal?: AbortSignal): Promise<string | null> {
  reportUnauthorized(401, token);
  return retried ? null : rotatedToken(token, signal);
}

function invalidSessionResponse(): ApiError {
  return new ApiError(200, "INVALID_RESPONSE", "The API returned unexpected authentication data.");
}

function isUser(value: unknown): value is User {
  return isRecord(value) && Number.isInteger(value.id) && typeof value.email === "string"
    && typeof value.full_name === "string" && value.is_active === true && typeof value.created_at === "string"
    && (value.role === "administrator" || value.role === "dataset_admin" || value.role === "annotator");
}

/** A new session, as the server sent it, with its expiry on this browser's clock. */
export interface SessionGrant extends LoginResponse {
  /**
   * The server's `expires_at` shifted by the difference between the response's `Date` header
   * and the local time it arrived, so a skewed clock neither refreshes every minute nor too late.
   * The server value when the `Date` header is unreadable.
   */
  localExpiresAt: string;
}

async function sessionRequest(path: string, options: RequestOptions): Promise<SessionGrant> {
  let serverDate = Number.NaN;
  let arrived = 0;
  const response = sessionResponse(await request<unknown>(path, {
    ...options,
    onResponse: (raw) => {
      arrived = Date.now();
      serverDate = Date.parse(raw.headers.get("Date") ?? "");
    },
  }));
  const local = Date.parse(response.expires_at) - serverDate + arrived;
  return { ...response, localExpiresAt: Number.isFinite(local) ? new Date(local).toISOString() : response.expires_at };
}

function sessionResponse(value: unknown): LoginResponse {
  if (!isRecord(value) || !isUser(value.user) || typeof value.access_token !== "string"
    || !value.access_token.trim() || value.token_type !== "bearer"
    || typeof value.expires_at !== "string" || !Number.isFinite(Date.parse(value.expires_at))) {
    throw invalidSessionResponse();
  }
  return { user: value.user, access_token: value.access_token, token_type: "bearer", expires_at: value.expires_at };
}

function toErrorBody(payload: unknown): ApiErrorBody | null {
  if (!isRecord(payload) || typeof payload.code !== "string" || typeof payload.message !== "string") {
    return null;
  }
  return {
    code: payload.code,
    message: payload.message,
    details: isRecord(payload.details) ? payload.details : null,
  };
}

function parseJson(text: string): { ok: boolean; value: unknown } {
  if (!text) {
    return { ok: true, value: null };
  }
  try {
    return { ok: true, value: JSON.parse(text) as unknown };
  } catch {
    return { ok: false, value: null };
  }
}

function networkError(): ApiError {
  return new ApiError(
    0,
    "NETWORK_ERROR",
    "Could not reach the API. Is the backend running? Start it with " +
      "`uvicorn app.main:app --port 8000` in backend/ and retry.",
  );
}

async function errorFromResponse(response: Response): Promise<ApiError> {
  const text = await response.text();
  const body = toErrorBody(parseJson(text).value);
  return new ApiError(
    response.status,
    body?.code ?? `HTTP_${response.status}`,
    body?.message ?? `Request failed with status ${response.status}.`,
    body?.details ?? null,
  );
}

async function parseResponse<T>(response: Response): Promise<T> {
  if (response.status === 204) {
    return undefined as unknown as T;
  }
  const text = await response.text().catch((failure: unknown) => {
    if (!(failure instanceof TypeError)) throw failure;
    if (response.ok) throw networkError();
    // The headers still identify the HTTP error when the body is interrupted.
    return "";
  });
  const parsed = parseJson(text);
  if (!response.ok) {
    const body = toErrorBody(parsed.value);
    throw new ApiError(
      response.status,
      body?.code ?? `HTTP_${response.status}`,
      body?.message ?? `Request failed with status ${response.status}.`,
      body?.details ?? null,
    );
  }
  if (!parsed.ok) {
    throw new ApiError(
      response.status,
      "INVALID_RESPONSE",
      "The server returned a response that is not valid JSON.",
    );
  }
  return parsed.value as T;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  const auth = options.token === undefined
    ? workspaceRequest(options.signal)
    : { token: options.token, signal: AbortSignal.any([
      ...(options.signal ? [options.signal] : []), AbortSignal.timeout(10_000),
    ]) };
  const { token, signal } = auth;
  function checkAborted() {
    if (signal?.aborted && signal.reason?.name === "TimeoutError") {
      throw new ApiError(0, "TIMEOUT", "The API did not respond in time.");
    }
    signal?.throwIfAborted();
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  let body: string | undefined;
  if (options.body !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(options.body);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: options.method ?? "GET",
      headers,
      body,
      signal,
      cache: options.token === undefined ? undefined : "no-store",
      redirect: options.token === undefined ? undefined : "error",
      credentials: options.token === "" ? "omit" : "same-origin",
    });
  } catch {
    checkAborted();
    throw networkError();
  }
  checkAborted();
  options.onResponse?.(response);
  if (options.token !== undefined && response.redirected) throw invalidSessionResponse();
  if (options.token === undefined && response.status === 401 && token) {
    // The server authenticates before any side effect, so a rejected write is safe to send again.
    const next = await recoverUnauthorized(token, Boolean(options.rotated), signal);
    checkAborted();
    if (next) {
      void response.body?.cancel().catch(() => undefined);
      return request<T>(path, { ...options, rotated: true });
    }
  }
  if (response.ok && options.expectedStatus !== undefined && response.status !== options.expectedStatus) {
    throw new ApiError(response.status, "INVALID_RESPONSE", "The API returned an unexpected status.");
  }
  checkAborted();
  try {
    const result = await parseResponse<T>(response);
    checkAborted();
    if (options.token === undefined) assertWorkspaceToken(token);
    options.onHeaders?.(response.headers);
    return result;
  } catch (failure) {
    checkAborted();
    throw failure;
  }
}

// --------------------------------------------------------------------------- //
// Media URLs used directly by <video> / <a> elements
// --------------------------------------------------------------------------- //

export function videoStreamUrl(videoId: number): string {
  return `${API_BASE}/videos/${videoId}/stream`;
}

export function candidateClipUrl(candidateId: number): string {
  return `${API_BASE}/candidates/${candidateId}/clip`;
}

export function candidateThumbnailUrl(candidateId: number): string {
  return `${API_BASE}/candidates/${candidateId}/thumbnail`;
}

// --------------------------------------------------------------------------- //
// Endpoints
// --------------------------------------------------------------------------- //

async function reviewRequest(path: string, options: RequestOptions) {
  let etag: string | null = null;
  const candidate = await request<Candidate>(path, {
    ...options, onHeaders: headers => { etag = headers.get("ETag"); },
  });
  return { candidate, etag: etag as string | null };
}

export const api = {
  // System
  getHealth: (signal?: AbortSignal): Promise<Health> =>
    request<Health>("/health", { signal }),

  listAdapters: (signal?: AbortSignal): Promise<AdaptersResponse> =>
    request<AdaptersResponse>("/adapters", { signal }),

  refinePrompt: (input: PromptRefineInput, signal?: AbortSignal): Promise<PromptRefineResult> =>
    request<PromptRefineResult>("/prompts/refine", { method: "POST", body: input, signal }),

  listDatasets: (signal?: AbortSignal) => request<Dataset[]>("/datasets", { signal }),

  getDataset: (id: number, signal?: AbortSignal) => request<Dataset>(`/datasets/${id}`, { signal }),

  createDataset: (name: string) => request<Dataset>("/datasets", { method: "POST", body: { name } }),

  async listSearches(datasetId: number, signal?: AbortSignal): Promise<Search[]> {
    const searches: Search[] = [];
    const limit = 500;
    for (let offset = 0; ; offset += limit) {
      const page = await request<Search[]>(`/datasets/${datasetId}/searches?limit=${limit}&offset=${offset}`, { signal });
      searches.push(...page);
      if (page.length < limit) return searches;
    }
  },

  getSearch: async (datasetId: number, id: number, signal?: AbortSignal) => {
    const search = await request<SearchDetail>(`/searches/${id}`, { signal });
    if (search.dataset_id !== datasetId) throw new ApiError(404, "SEARCH_NOT_FOUND", "Search not found in this dataset.");
    return search;
  },

  createSearch: (datasetId: number, input: SearchInput, key: string) =>
    request<SearchDetail>(`/datasets/${datasetId}/searches`, {
      method: "POST", body: input, headers: { "Idempotency-Key": key },
    }),

  changeSearch: (datasetId: number, id: number, operation: "cancel" | "retry") =>
    request<SearchDetail>(`/datasets/${datasetId}/searches/${id}/${operation}`, { method: "POST" }),

  /**
   * Every candidate of a search, read in pages of 1,000 with `offset`. The server
   * orders rows by (video, start, rank, id). A row inserted before the offset while
   * the pages are read shifts the later ones, so a row seen twice means the list
   * changed and one row may be missing: the read still goes to the last page, then
   * starts over, a few times at most, then reports `CANDIDATES_CHANGED` with the rows
   * of every read. When a page after the very first one fails on
   * the server or network side, including the first page of a new read, the rows
   * already read are kept and the failure is returned in `partialError`. `changed` says
   * the search's `candidates_total` is out of date: it is true when the list changed
   * during every read, or when a failure ended the loading after a change was seen.
   * A later complete read that sees no change clears it, since that read stands alone.
   */
  async searchCandidates(
    id: number,
    signal?: AbortSignal,
  ): Promise<{ candidates: Candidate[]; partialError: ApiError | null; changed: boolean }> {
    // Rows from the reads that were interrupted by a change, kept in case a later read fails.
    const earlier = new Map<number, Candidate>();
    let read = new Map<number, Candidate>();
    const kept = () => serverOrder([...new Map([...earlier, ...read]).values()]);
    for (let attempt = 0; attempt < CANDIDATE_READ_ATTEMPTS; attempt += 1) {
      for (const [key, candidate] of read) earlier.set(key, candidate);
      read = new Map();
      let changed = false;
      // A shift only repeats rows, so the read continues to the end and loses none of the later pages.
      for (let offset = 0; ; offset += CANDIDATE_PAGE_LIMIT) {
        let page: Candidate[];
        try {
          page = await request<Candidate[]>(
            `/searches/${id}/candidates?limit=${CANDIDATE_PAGE_LIMIT}&offset=${offset}`,
            { signal },
          );
        } catch (failure) {
          // Nothing read yet, cancellation and access errors (401, 403, 404) fail the whole load.
          const nothingRead = attempt === 0 && offset === 0;
          if (nothingRead || !(failure instanceof ApiError) || (failure.status !== 0 && failure.status < 500)) {
            throw failure;
          }
          // A failed new read, or a shift already seen in this one, still means the list changed.
          return { candidates: kept(), partialError: failure, changed: changed || attempt > 0 };
        }
        for (const candidate of page) {
          if (read.has(candidate.id)) changed = true;
          read.set(candidate.id, candidate);
        }
        if (page.length < CANDIDATE_PAGE_LIMIT) break;
      }
      // A read that saw no change stands alone: rows from earlier reads may have been deleted since.
      if (!changed) return { candidates: [...read.values()], partialError: null, changed: false };
    }
    return {
      candidates: kept(),
      partialError: new ApiError(
        0,
        "CANDIDATES_CHANGED",
        "The search added candidates while the list was loading, so some may be missing.",
      ),
      changed: true,
    };
  },

  listMembers: (datasetId: number, signal?: AbortSignal) =>
    request<DatasetMember[]>(`/datasets/${datasetId}/members`, { signal }),

  addMember: (datasetId: number, email: string) =>
    request<DatasetMember>(`/datasets/${datasetId}/members`, { method: "POST", body: { email } }),

  removeMember: (datasetId: number, userId: number) =>
    request<void>(`/datasets/${datasetId}/members/${userId}`, { method: "DELETE" }),

  listVideos: (datasetId: number, signal?: AbortSignal) =>
    request<Video[]>(`/datasets/${datasetId}/videos`, { signal }),

  getVideo: (videoId: number, signal?: AbortSignal): Promise<Video> =>
    request<Video>(`/videos/${videoId}`, { signal }),

  /** Deletes the video, its jobs, candidates, review decisions and clips. */
  deleteVideo: (videoId: number): Promise<void> =>
    request<void>(`/videos/${videoId}`, { method: "DELETE" }),

  uploadVideo: (
    datasetId: number,
    file: File,
    onProgress?: (fraction: number) => void,
  ): Promise<Video> => {
    // The upload belongs to the workspace open now (a token rotation keeps it). If that workspace
    // closes while the upload waits to start, even when another one reopens with the same session,
    // the upload is cancelled: its page and progress are gone, so it must not run unseen.
    const opened = workspace?.controller.signal;
    const upload = () => whileUploading(() => uploadWithProgress(datasetId, file, onProgress, opened));
    return (uploadPreparation ? uploadPreparation().then(upload) : upload()).catch((error: unknown) =>
      cancelledUpload(opened?.aborted ? opened.reason : error));
  },

  getJob: (id: number, signal?: AbortSignal) => request<Job>(`/jobs/${id}`, { signal }),

  listExports: (datasetId: number, signal?: AbortSignal) =>
    request<DatasetExport[]>(`/datasets/${datasetId}/exports`, { signal }),

  createExport: (datasetId: number, includeUnreviewed: boolean) =>
    request<ExportCreated>(`/datasets/${datasetId}/exports`, {
      method: "POST", body: { include_unreviewed: includeUnreviewed },
    }),

  deleteExport: (id: number) => request<void>(`/exports/${id}`, { method: "DELETE" }),

  // Annotations
  getReview: (id: number, signal?: AbortSignal) =>
    reviewRequest(`/candidates/${id}`, { signal }),

  upsertAnnotation: (id: number, input: AnnotationInput, etag: string | null) =>
    reviewRequest(`/candidates/${id}/annotation`, {
      method: "PUT", body: input, headers: etag === null ? { "If-None-Match": "*" } : { "If-Match": etag },
    }),

  deleteAnnotation: (id: number, etag: string): Promise<void> =>
    request<void>(`/candidates/${id}/annotation`, { method: "DELETE", headers: { "If-Match": etag } }),

  // Accounts (USR-1, USR-5, NFR-12)
  login: async (email: string, password: string, signal?: AbortSignal): Promise<SessionGrant> =>
    sessionRequest("/auth/login", {
      method: "POST", body: { email, password }, token: "", signal, expectedStatus: 200,
    }),

  logout: (token: string, signal?: AbortSignal): Promise<void> =>
    request<void>("/auth/logout", { method: "POST", token, signal, expectedStatus: 204 }),

  /**
   * Rotates a session (NFR-13): the server revokes `token` and returns a fresh
   * session for the same user. Works shortly after expiry (server grace period).
   */
  refresh: async (token: string, signal?: AbortSignal): Promise<SessionGrant> =>
    sessionRequest("/auth/refresh", {
      method: "POST", token, signal, expectedStatus: 200,
    }),

  /** Always 202, whether or not the email is registered (no account enumeration). */
  requestPasswordReset: async (email: string, signal?: AbortSignal): Promise<void> => {
    await request<unknown>("/auth/password-reset/request", {
      method: "POST", body: { email }, token: "", signal, expectedStatus: 202,
    });
  },

  /** Redeems a single-use reset token. The server signs out every session of the account. */
  confirmPasswordReset: async (token: string, newPassword: string, signal?: AbortSignal): Promise<void> => {
    await request<unknown>("/auth/password-reset/confirm", {
      method: "POST", body: { token, new_password: newPassword }, token: "", signal, expectedStatus: 200,
    });
  },

  me: async (token: string, signal?: AbortSignal): Promise<User> => {
    const user = await request<unknown>("/auth/me", { signal, token, expectedStatus: 200 });
    if (!isUser(user)) throw invalidSessionResponse();
    return user;
  },

  acceptInvitation: async (token: string, fullName: string, password: string, signal?: AbortSignal): Promise<SessionGrant> =>
    sessionRequest("/auth/accept-invitation", {
      method: "POST",
      body: { token, full_name: fullName, password },
      token: "", signal, expectedStatus: 201,
    }),

  createInvitation: (email: string, role: UserRole): Promise<InvitationCreated> =>
    request<InvitationCreated>("/auth/invitations", { method: "POST", body: { email, role } }),

  listUsers: (signal?: AbortSignal): Promise<User[]> => request<User[]>("/auth/users", { signal }),

  /**
   * Probe used at start-up: succeeds when the deployment does not require a
   * sign-in (development), fails with 401 when it does.
   */
  probeOpenAccess: async (signal?: AbortSignal): Promise<void> => {
    const datasets = await request<unknown>("/datasets", { signal, token: "", expectedStatus: 200 });
    if (!Array.isArray(datasets) || !datasets.every((dataset: unknown) =>
      isRecord(dataset) && Number.isInteger(dataset.id) && typeof dataset.name === "string"
      && typeof dataset.description === "string" && typeof dataset.created_at === "string"
      && typeof dataset.updated_at === "string"
      && (dataset.created_by_id === null || Number.isInteger(dataset.created_by_id)))) {
      throw invalidSessionResponse();
    }
  },
};

/**
 * Uploads with XMLHttpRequest because `fetch` cannot report upload progress.
 * The multipart field name is `file`, as required by the backend.
 */
function uploadWithProgress(
  datasetId: number,
  file: File,
  onProgress?: (fraction: number) => void,
  opened?: AbortSignal,
): Promise<Video> {
  // Checked just before sending: an aborted signal would never fire the abort listener below.
  opened?.throwIfAborted();
  const { token, signal } = workspaceRequest(opened);
  return new Promise<Video>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}/datasets/${datasetId}/videos`);
    xhr.setRequestHeader("Accept", "application/json");
    if (token) {
      xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    }

    xhr.upload.onprogress = (event: ProgressEvent) => {
      if (event.lengthComputable && onProgress && event.total > 0) {
        onProgress(Math.min(1, event.loaded / event.total));
      }
    };

    const abort = () => xhr.abort();
    signal?.addEventListener("abort", abort, { once: true });
    xhr.onloadend = () => signal?.removeEventListener("abort", abort);
    xhr.onload = () => {
      try {
        signal?.throwIfAborted();
        assertWorkspaceToken(token);
      } catch (error) {
        reject(error);
        return;
      }
      reportUnauthorized(xhr.status, token);
      const parsed = parseJson(xhr.responseText);
      if (xhr.status >= 200 && xhr.status < 300) {
        if (!parsed.ok || parsed.value === null) {
          reject(
            new ApiError(
              xhr.status,
              "INVALID_RESPONSE",
              "The upload finished but the server response could not be read.",
            ),
          );
          return;
        }
        resolve(parsed.value as Video);
        return;
      }
      const body = toErrorBody(parsed.value);
      reject(
        new ApiError(
          xhr.status,
          body?.code ?? `HTTP_${xhr.status}`,
          body?.message ?? `Upload failed with status ${xhr.status}.`,
          body?.details ?? null,
        ),
      );
    };

    xhr.onerror = () => reject(networkError());
    xhr.onabort = () => reject(new ApiError(0, "UPLOAD_ABORTED", "The upload was cancelled."));

    const form = new FormData();
    form.append("file", file, file.name);
    try {
      xhr.send(form);
    } catch (error) {
      signal?.removeEventListener("abort", abort);
      reject(error);
    }
  });
}

/** Idempotency key so a double-click cannot enqueue two identical jobs. */
export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `job-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

/** Native media elements cannot send a bearer header. Keep the bytes in the workspace lifetime. */
export async function fetchMedia(path: string, localSignal: AbortSignal, rotated = false): Promise<Blob> {
  const origin = window.location.origin;
  const url = URL.canParse(path, origin) ? new URL(path, origin) : null;
  if (!url || !["http:", "https:"].includes(url.protocol) || url.origin !== origin ||
      url.username || url.password || !url.pathname.startsWith(API_BASE + "/") ||
      !/^\/(?:videos\/\d+\/stream|candidates\/\d+\/(?:clip|thumbnail)|exports\/\d+\/download)$/.test(url.pathname.slice(API_BASE.length))) {
    throw new ApiError(0, "INVALID_MEDIA_URL", "The requested media address is invalid.");
  }
  const { token, signal } = workspaceRequest(localSignal);
  signal?.throwIfAborted();
  const headers = token ? { Authorization: `Bearer ${token}` } : undefined;
  const response = await fetch(url.href, { headers, signal, cache: "no-store", redirect: "error" });
  signal?.throwIfAborted();
  if (response.status === 401 && token) {
    const next = await recoverUnauthorized(token, rotated, signal);
    signal?.throwIfAborted();
    if (next) {
      void response.body?.cancel().catch(() => undefined);
      return fetchMedia(path, localSignal, true);
    }
  }
  if (!response.ok) throw await errorFromResponse(response);
  const blob = await response.blob();
  signal?.throwIfAborted();
  assertWorkspaceToken(token);
  return blob;
}

/** Fetches an export archive with the bearer token and saves it through a temporary link. */
export async function downloadExport(exportId: number, filename: string): Promise<void> {
  const blob = await fetchMedia(`${API_BASE}/exports/${exportId}/download`, new AbortController().signal);
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.style.display = "none";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** The candidate listing order: (video, start, rank, id). */
function serverOrder(candidates: Candidate[]): Candidate[] {
  return candidates.sort((a, b) =>
    a.video_id - b.video_id || a.start_seconds - b.start_seconds || a.rank - b.rank || a.id - b.id);
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError;
}

export function toApiError(value: unknown): ApiError {
  if (value instanceof ApiError) {
    return value;
  }
  if (value instanceof Error) {
    return new ApiError(0, "CLIENT_ERROR", value.message);
  }
  return new ApiError(0, "CLIENT_ERROR", "An unexpected error occurred.");
}

/** Annotates a candidate as reviewed locally, mirroring the server response. */
export function withAnnotation(candidate: Candidate, annotation: Annotation | null): Candidate {
  return {
    ...candidate,
    annotation,
    review_state: annotation ? "reviewed" : "unreviewed",
  };
}
