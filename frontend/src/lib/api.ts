/**
 * Typed client for the VLM Annotate FastAPI service.
 *
 * All requests are relative (`/api/v1/...`): Vite proxies them in development
 * and the FastAPI process serves the built app in production. Errors are always
 * raised as `ApiError` carrying the server's `code`, `message` and `details`.
 */
import type {
  AdminBenchmarks,
  Dataset,
  DatasetStats,
  Search,
  SearchDetail,
  SearchInput,
  AdaptersResponse,
  Annotation,
  AnnotationInput,
  Candidate,
  DatasetExport,
  DatasetMember,
  EmailService,
  EmailTestResult,
  ExportCreated,
  Health,
  InvitationCreated,
  Job,
  LoginResponse,
  PasswordResetLink,
  PromptRefineInput,
  PromptRefineResult,
  User,
  UserRole,
  Video,
} from "../types";
import type { ApiErrorBody } from "../types";

export const API_BASE = "/api/v1";
// Holds the session token returned by POST /auth/login (or a deployment-wide
// VLM_API_TOKEN in older setups). Sent as `Authorization: Bearer <token>`.
export const TOKEN_STORAGE_KEY = "vlm-annotate.api-token";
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

export function storeToken(token: string): void {
  const store = localStorageOrNull();
  if (!store) {
    if (token) throw new Error("Browser storage is unavailable. Enable it to sign in.");
    return;
  }
  const trimmed = token.trim();
  if (trimmed) {
    store.setItem(TOKEN_STORAGE_KEY, trimmed);
  } else {
    store.removeItem(TOKEN_STORAGE_KEY);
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
  if (workspace && token !== getStoredToken()) throw new DOMException("Session changed", "AbortError");
}

let sessionUnauthorized: ((token: string, code?: string) => void) | undefined;

export function watchSessionUnauthorized(listener: (token: string, code?: string) => void): () => void {
  sessionUnauthorized = listener;
  return () => {
    if (sessionUnauthorized === listener) sessionUnauthorized = undefined;
  };
}

function reportUnauthorized(status: number, token: string, code?: string): void {
  if (status !== 401 || !token || token !== getStoredToken()) return;
  // Keep the long-standing one-argument callback for ordinary 401s; only the
  // dedicated inactivity code needs a second argument for the readable notice.
  if (code === "SESSION_INACTIVITY_EXPIRED") sessionUnauthorized?.(token, code);
  else sessionUnauthorized?.(token);
}

function invalidSessionResponse(): ApiError {
  return new ApiError(200, "INVALID_RESPONSE", "The server returned unexpected sign-in data.");
}

function isUser(value: unknown): value is User {
  return isRecord(value) && Number.isInteger(value.id) && typeof value.email === "string"
    && typeof value.full_name === "string" && value.is_active === true && typeof value.created_at === "string"
    && (value.role === "administrator" || value.role === "dataset_admin" || value.role === "annotator");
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
    "Could not reach the server. Check your connection and try again.",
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
      throw new ApiError(0, "TIMEOUT", "The server did not respond in time. Try again.");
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
  if (options.token !== undefined && response.redirected) throw invalidSessionResponse();
  if (response.ok && options.expectedStatus !== undefined && response.status !== options.expectedStatus) {
    throw new ApiError(response.status, "INVALID_RESPONSE", "The server returned an unexpected status.");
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
    if (
      options.token === undefined
      && failure instanceof ApiError
      && failure.status === 401
    ) {
      reportUnauthorized(401, token, failure.code);
    }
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

  /** The same public route for signed-out pages: sends no session token. */
  getPublicHealth: (signal?: AbortSignal): Promise<Health> =>
    request<Health>("/health", { signal, token: "", expectedStatus: 200 }),

  listAdapters: (signal?: AbortSignal): Promise<AdaptersResponse> =>
    request<AdaptersResponse>("/adapters", { signal }),

  refinePrompt: (input: PromptRefineInput, signal?: AbortSignal): Promise<PromptRefineResult> =>
    request<PromptRefineResult>("/prompts/refine", { method: "POST", body: input, signal }),

  listDatasets: (signal?: AbortSignal) => request<Dataset[]>("/datasets", { signal }),

  datasetStats: (signal: AbortSignal) => request<DatasetStats[]>("/datasets/stats", { signal }),

  getDataset: (id: number, signal?: AbortSignal) => request<Dataset>(`/datasets/${id}`, { signal }),

  createDataset: (name: string) => request<Dataset>("/datasets", { method: "POST", body: { name } }),

  /** Deletes the dataset with its videos, searches, candidates, review decisions and exports. */
  deleteDataset: (id: number, etag: string, videos: number, searches: number): Promise<void> =>
    request<void>(`/datasets/${id}?expected_videos=${videos}&expected_searches=${searches}`, {
      method: "DELETE", headers: { "If-Match": etag },
    }),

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

  /** `extend` runs the search on the dataset's videos it has not covered yet (DS-7). */
  changeSearch: (datasetId: number, id: number, operation: "cancel" | "retry" | "extend") =>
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
  ): Promise<Video> => uploadWithProgress(datasetId, file, onProgress),

  getJob: (id: number, signal?: AbortSignal) => request<Job>(`/jobs/${id}`, { signal }),

  listExports: (datasetId: number, signal?: AbortSignal) =>
    request<DatasetExport[]>(`/datasets/${datasetId}/exports`, { signal }),

  /** Accepted candidates are always exported; rejected (as negatives) and unreviewed ones on request. */
  createExport: (
    datasetId: number,
    includeUnreviewed: boolean,
    format: "zip" | "openlabel" | "activitynet" | "thumos" = "zip",
    includeRejected = false,
  ) =>
    request<ExportCreated>(`/datasets/${datasetId}/exports`, {
      method: "POST",
      body: { include_unreviewed: includeUnreviewed, include_rejected: includeRejected, format },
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
  login: async (email: string, password: string, signal?: AbortSignal): Promise<LoginResponse> =>
    sessionResponse(await request<unknown>("/auth/login", {
      method: "POST", body: { email, password }, token: "", signal, expectedStatus: 200,
    })),

  logout: (token: string, signal?: AbortSignal): Promise<void> => {
    if (mediaSession?.token === token) mediaSession = undefined;
    return request<void>("/auth/logout", { method: "POST", token, signal, expectedStatus: 204 });
  },

  me: async (token: string, signal?: AbortSignal, passive = false): Promise<User> => {
    const user = await request<unknown>("/auth/me", {
      signal, token, expectedStatus: 200,
      headers: passive ? { "X-Session-Check": "passive" } : undefined,
    });
    if (!isUser(user)) throw invalidSessionResponse();
    return user;
  },

  acceptInvitation: async (token: string, fullName: string, password: string, signal?: AbortSignal): Promise<LoginResponse> =>
    sessionResponse(await request<unknown>("/auth/accept-invitation", {
      method: "POST",
      body: { token, full_name: fullName, password },
      token: "", signal, expectedStatus: 201,
    })),

  createInvitation: (email: string, role: UserRole): Promise<InvitationCreated> =>
    request<InvitationCreated>("/auth/invitations", { method: "POST", body: { email, role } }),

  createPasswordResetLink: (userId: number): Promise<PasswordResetLink> =>
    request<PasswordResetLink>("/auth/password-reset/links", {
      method: "POST", body: { user_id: userId }, expectedStatus: 201,
    }),

  requestPasswordReset: async (email: string, signal?: AbortSignal): Promise<void> => {
    await request<unknown>("/auth/password-reset/request", {
      method: "POST", body: { email }, token: "", signal, expectedStatus: 202,
    });
  },

  confirmPasswordReset: async (token: string, newPassword: string, signal?: AbortSignal): Promise<void> => {
    await request<unknown>("/auth/password-reset/confirm", {
      method: "POST", body: { token, new_password: newPassword }, token: "", signal, expectedStatus: 200,
    });
  },

  listUsers: (signal?: AbortSignal): Promise<User[]> => request<User[]>("/auth/users", { signal }),

  /** Administrator only (USR-7): change an account's global role or (de)activate it. */
  updateUser: (userId: number, changes: { role?: UserRole; is_active?: boolean }): Promise<User> =>
    request<User>(`/auth/users/${userId}`, { method: "PATCH", body: changes }),

  /** Admin-only verified benchmarks + plug-and-play adapter evaluation contract. */
  getAdminBenchmarks: (signal?: AbortSignal): Promise<AdminBenchmarks> =>
    request<AdminBenchmarks>("/admin/benchmarks", { signal }),

  /** Administrator Email page: delivery settings (read-only) and the outbox. */
  getEmailService: (signal?: AbortSignal): Promise<EmailService> =>
    request<EmailService>("/admin/email", { signal }),

  /** Sends one email now, bypassing the queue; errors carry a safe diagnostic. */
  sendTestEmail: (to: string): Promise<EmailTestResult> =>
    request<EmailTestResult>("/admin/email/test", { method: "POST", body: { to } }),

  clearFailedEmails: (): Promise<{ removed: number }> =>
    request<{ removed: number }>("/admin/email/failed", { method: "DELETE" }),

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
): Promise<Video> {
  const { token, signal } = workspaceRequest();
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
      if (xhr.status === 401) reportUnauthorized(xhr.status, token, body?.code);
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
    xhr.onabort = () => reject(new ApiError(0, "UPLOAD_ABORTED", "The upload was canceled."));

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

// --------------------------------------------------------------------------- //
// Media playback session
// --------------------------------------------------------------------------- //

// <video src> cannot send a bearer header. POST /auth/media-session stores the
// session token in an HttpOnly cookie that only the two media GET routes accept,
// so the browser can stream with Range requests. Memoised per token: a different
// token (login as another user, logout) mints again, a failure is not cached.
let mediaSession: { token: string; ready: Promise<void> } | undefined;

/** Resolves once `<video src>` can authenticate; a no-op without a stored token (dev mode). */
export function ensureMediaSession(force = false): Promise<void> {
  const token = getStoredToken();
  if (!token) {
    mediaSession = undefined;
    return Promise.resolve();
  }
  if (!force && mediaSession?.token === token) return mediaSession.ready;
  const entry = {
    token,
    ready: request<void>("/auth/media-session", { method: "POST", token, expectedStatus: 204 })
      .catch((failure: unknown) => {
        if (mediaSession === entry) mediaSession = undefined;
        if (failure instanceof ApiError) reportUnauthorized(failure.status, token, failure.code);
        throw failure;
      }),
  };
  mediaSession = entry;
  return entry.ready;
}

/**
 * A <video> hides HTTP errors behind a generic `error` event. Re-request the first
 * byte with the bearer header to learn why: resolves to the server's ApiError, or
 * null when the server serves the media fine (cookie or codec problem).
 */
export async function probeMedia(path: string, localSignal: AbortSignal): Promise<ApiError | null> {
  const url = trustedMediaUrl(path, PLAYBACK_ROUTES);
  const { token, signal } = workspaceRequest(localSignal);
  signal?.throwIfAborted();
  const headers: Record<string, string> = { Range: "bytes=0-0" };
  if (token) headers.Authorization = `Bearer ${token}`;
  let response: Response;
  try {
    response = await fetch(url.href, { headers, signal, cache: "no-store", redirect: "error" });
  } catch {
    signal?.throwIfAborted();
    return networkError();
  }
  signal?.throwIfAborted();
  if (response.ok) {
    void response.body?.cancel();
    return null;
  }
  const problem = await errorFromResponse(response);
  reportUnauthorized(response.status, token, problem.code);
  return problem;
}

const MEDIA_ROUTES = /^\/(?:videos\/\d+\/stream|candidates\/\d+\/(?:clip|thumbnail)|exports\/\d+\/download)$/;
const PLAYBACK_ROUTES = /^\/(?:videos\/\d+\/stream|candidates\/\d+\/clip)$/;

/** The bearer token is only ever sent to a same-origin, credential-free URL of a trusted media route. */
function trustedMediaUrl(path: string, routes: RegExp): URL {
  const origin = window.location.origin;
  const url = URL.canParse(path, origin) ? new URL(path, origin) : null;
  if (!url || !["http:", "https:"].includes(url.protocol) || url.origin !== origin ||
      url.username || url.password || !url.pathname.startsWith(API_BASE + "/") ||
      !routes.test(url.pathname.slice(API_BASE.length))) {
    throw new ApiError(0, "INVALID_MEDIA_URL", "The requested media address is invalid.");
  }
  return url;
}

/** Fetches a whole file as a Blob with the bearer token (thumbnails, export archives; not for playback). */
export async function fetchMedia(path: string, localSignal: AbortSignal): Promise<Blob> {
  const url = trustedMediaUrl(path, MEDIA_ROUTES);
  const { token, signal } = workspaceRequest(localSignal);
  signal?.throwIfAborted();
  const headers = token ? { Authorization: `Bearer ${token}` } : undefined;
  const response = await fetch(url.href, { headers, signal, cache: "no-store", redirect: "error" });
  signal?.throwIfAborted();
  if (!response.ok) {
    const problem = await errorFromResponse(response);
    reportUnauthorized(response.status, token, problem.code);
    throw problem;
  }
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
