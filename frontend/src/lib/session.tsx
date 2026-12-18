import type { ReactNode } from "react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import type { User, UserRole } from "../types";
import {
  adoptTokenRotation, api, beginTokenRotation, getStoredExpiry, getStoredToken, prepareUploads, setWorkspaceSession,
  storeToken, TOKEN_STORAGE_KEY, toApiError, watchSessionUnauthorized, ApiError, type SessionGrant,
} from "./api";
import { canManage } from "./search";
import { resetWorkspaceRoute } from "./router";
import { endSession, monitorSession, resolveSession, SESSION_ENDED, type SessionSnapshot } from "./sessionLifecycle";
import {
  ACTIVITY_WINDOW_MS, isRotationOf, recordRotation, refreshBeforeUpload, refreshDue, refreshRetryable, uploadInProgress, withRefreshLock,
} from "./sessionRefresh";
import { ReviewDrafts } from "./reviewDrafts";

/**
 * rotated: a new token is in use · ended: the server refused it (sign in again) ·
 * failed: tried, but the server may accept it later (network, timeout, 429, 5xx) · unavailable: not attempted.
 */
export type RefreshOutcome = "rotated" | "ended" | "failed" | "unavailable";

export interface SessionState {
  mode: SessionSnapshot["mode"];
  user: User | null;
  role: UserRole | null;
  canManage: boolean;
  reviewerName: string;
  signIn: (email: string, password: string, signal: AbortSignal) => Promise<void>;
  acceptInvitation: (token: string, fullName: string, password: string, signal: AbortSignal) => Promise<void>;
  hasRetainedToken: boolean;
  signOut: (destination?: "signin") => Promise<void>;
  error: ApiError | null;
  notice: string;
  retrySession: () => void;
  /**
   * Rotates the session token in place; the workspace and its requests stay open.
   * `proactive` refreshes give way to video uploads in flight.
   */
  refreshSession: (options?: { proactive?: boolean }) => Promise<RefreshOutcome>;
  /** Asks the server whether this tab's session is still valid, and recovers or signs out if not. */
  checkSession: () => void;
  workspaceKey: number;
  reviewDrafts: ReviewDrafts;
}

const SessionContext = createContext<SessionState | null>(null);
const TAB_SIGNED_OUT = "The session ended in another tab. Sign in again to continue.";

// A non-secret generation distinguishes deliberate logout from expiry across tabs.
const LOGOUT_KEY = "vlm-annotate.logout-generation";

function logoutGeneration() {
  try { return window.localStorage.getItem(LOGOUT_KEY); } catch { return null; }
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [snapshot, setSnapshot] = useState<SessionSnapshot>({ mode: "loading" });
  const [workspaceKey, setWorkspaceKey] = useState(0);
  const workspace = useRef<{ token: string; user?: User } | null>(null);
  const operation = useRef<AbortController | null>(null);
  const logoutLifetime = useRef<AbortController | null>(null);
  const knownToken = useRef("");
  const reviewDrafts = useRef(new ReviewDrafts());
  const draftOwner = useRef<number | null>(null);

  const generation = useRef(logoutGeneration());
  const syncDrafts = useCallback(() => {
    const current = logoutGeneration();
    if (generation.current !== current) {
      generation.current = current;
      reviewDrafts.current.clear();
      draftOwner.current = null;
      resetWorkspaceRoute();
    }
  }, []);

  const show = useCallback((next: SessionSnapshot) => {
    const current = workspace.current;
    const allowed = next.mode === "signed-in" ? { token: next.token, user: next.user }
      : next.mode === "open" ? { token: "" } : null;
    if (current?.token !== allowed?.token || current?.user?.id !== allowed?.user?.id
        || current?.user?.role !== allowed?.user?.role) {
      setWorkspaceSession(allowed?.token ?? null);
      workspace.current = allowed;
      setWorkspaceKey((key) => key + 1);
    }
    syncDrafts();
    if (allowed && draftOwner.current !== (allowed.user?.id ?? null)) {
      if (draftOwner.current !== null) resetWorkspaceRoute();
      reviewDrafts.current.clear();
      draftOwner.current = allowed.user?.id ?? null;
    }
    setSnapshot(next);
  }, [syncDrafts]);

  const begin = useCallback(() => {
    operation.current?.abort();
    const controller = new AbortController();
    operation.current = controller;
    return controller.signal;
  }, []);

  const clearToken = useCallback(() => {
    try {
      storeToken("");
    } catch {
      // Close the workspace even when the browser refuses to update storage.
    }
    knownToken.current = getStoredToken();
  }, []);

  const lastActivity = useRef(Date.now());
  // Assigned below: refreshes a refused workspace token, and signs out only if that fails.
  const recoverRef = useRef<(token: string) => void>(() => undefined);

  const observe = useCallback((token: string, signal: AbortSignal, result: SessionSnapshot) => {
    if (signal.aborted || getStoredToken() !== token) return;
    if (token && result.mode === "signed-out" && workspace.current?.token === token) {
      if (Date.now() - lastActivity.current > ACTIVITY_WINDOW_MS) {
        show({ mode: "unavailable", error: new ApiError(401, "SESSION_IDLE", "Your session expired while idle. Try again to resume.") });
        return;
      }
      recoverRef.current(token);
      return;
    }
    if (token && result.mode === "signed-out") clearToken();
    show(result);
  }, [clearToken, show]);

  const watch = useCallback((token: string, signal: AbortSignal) => {
    const stop = monitorSession(token, (result) => observe(token, signal, result));
    signal.addEventListener("abort", stop, { once: true });
  }, [observe]);

  /** Moves the open workspace to a rotation of its own session; false if it is not one. */
  const adopt = useCallback((from: string, to: string): boolean => {
    const current = workspace.current;
    if (!current?.user) return false;
    if (current.token === to) return true;
    if (current.token !== from) return false;
    adoptTokenRotation(from, to);
    workspace.current = { token: to, user: current.user };
    knownToken.current = to;
    const next = begin();
    show({ mode: "signed-in", user: current.user, token: to });
    watch(to, next);
    return true;
  }, [begin, show, watch]);

  const retrySession = useCallback(function retry() {
    const signal = begin();
    const token = getStoredToken();
    knownToken.current = token;
    show({ mode: "loading" });
    void resolveSession(signal, token).then(async (result) => {
      if (signal.aborted) return;
      // A renewal in this tab changes storage without dispatching a storage event here.
      if (getStoredToken() !== token) return retry();
      if (token && result.mode === "signed-out") {
        // The stored session may have expired while no tab was open: try the server's grace period.
        // Under the lock, so tabs opening together do not revoke each other's refresh.
        const attempt: { failure: ApiError | null } = { failure: null };
        const renewed = await withRefreshLock(async () => {
          if (signal.aborted || getStoredToken() !== token) return null;
          const response = await api.refresh(token, signal).catch((failure: unknown) => {
            attempt.failure = toApiError(failure);
            return null;
          });
          if (!response) return null;
          if (signal.aborted || getStoredToken() !== token) {
            void api.logout(response.access_token).catch(() => undefined);
            return null;
          }
          recordRotation(token, response.access_token);
          storeToken(response.access_token, response.localExpiresAt);
          return response;
        }).catch(() => null);
        if (signal.aborted) return;
        if (getStoredToken() !== token && !renewed) return retry();
        if (!renewed && attempt.failure && refreshRetryable(attempt.failure.status)) {
          // The server may still accept this session: keep it and offer a retry.
          show({ mode: "unavailable", error: attempt.failure });
          return;
        }
        if (renewed) {
          knownToken.current = renewed.access_token;
          show({ mode: "signed-in", user: renewed.user, token: renewed.access_token });
          watch(renewed.access_token, signal);
          return;
        }
      }
      observe(token, signal, result);
      if (token && result.mode !== "signed-out") watch(token, signal);
    }).catch((failure: unknown) => {
      if (!signal.aborted) show({ mode: "unavailable", error: toApiError(failure) });
    });
  }, [begin, observe, show, watch]);

  useEffect(() => {
    setWorkspaceSession(null);
    const lifetime = new AbortController();
    logoutLifetime.current = lifetime;
    const expire = watchSessionUnauthorized((token) => {
      if (workspace.current?.token !== token || getStoredToken() !== token) return;
      // Synchronous: the refresh must start before the rejected request waits for it.
      recoverRef.current(token);
    });
    const sync = (event: StorageEvent) => {
      if (event.key !== null && event.key !== TOKEN_STORAGE_KEY && event.key !== LOGOUT_KEY) return;
      syncDrafts();
      const token = getStoredToken();
      if (token === knownToken.current) return;
      // Another tab refreshed this session: keep the workspace instead of reopening it.
      const held = workspace.current?.token;
      if (token && held && held === knownToken.current && isRotationOf(held, token) && adopt(held, token)) return;
      if (token) retrySession();
      else {
        begin();
        knownToken.current = "";
        show({ mode: "signed-out", notice: TAB_SIGNED_OUT });
      }
    };
    window.addEventListener("storage", sync);
    retrySession();
    return () => {
      window.removeEventListener("storage", sync);
      expire();
      operation.current?.abort();
      lifetime.abort();
      logoutLifetime.current = null;
      setWorkspaceSession(null);
      workspace.current = null;
    };
  }, [adopt, begin, clearToken, retrySession, show, syncDrafts]);

  const authenticate = useCallback(async (
    request: (signal: AbortSignal) => Promise<SessionGrant>, pageSignal: AbortSignal,
  ) => {
    const token = getStoredToken();
    // A fresh sign-in takes precedence over a pending logout acknowledgement.
    const current = snapshot.mode === "signed-out" ? begin() : operation.current?.signal;
    const signal = current ? AbortSignal.any([current, pageSignal]) : pageSignal;
    const response = await request(signal);
    signal.throwIfAborted();
    if (getStoredToken() !== token) throw new DOMException("Session changed", "AbortError");
    storeToken(response.access_token, response.localExpiresAt);
    const next = begin();
    knownToken.current = response.access_token;
    show({ mode: "signed-in", user: response.user, token: response.access_token });
    watch(response.access_token, next);
  }, [begin, show, snapshot.mode, watch]);

  const refreshing = useRef<Promise<RefreshOutcome> | null>(null);
  const refreshFailure = useRef<ApiError | null>(null);
  const refreshSession = useCallback((options?: { proactive?: boolean }): Promise<RefreshOutcome> => {
    if (refreshing.current) return refreshing.current;
    const from = workspace.current?.token;
    const user = workspace.current?.user;
    if (!from || !user || getStoredToken() !== from) return Promise.resolve("unavailable");
    const settle = beginTokenRotation(from);
    const attempt = (async (): Promise<RefreshOutcome> => {
      try {
        return await withRefreshLock(async (): Promise<RefreshOutcome> => {
          const stored = getStoredToken();
          if (stored !== from || workspace.current?.token !== from) return follow();
          // An upload sends its token only after its whole body: rotating now would refuse it.
          // The proactive check runs again every minute.
          if (options?.proactive && await uploadInProgress()) return "unavailable";
          const response = await api.refresh(from, logoutLifetime.current?.signal);
          const to = response.access_token;
          if (getStoredToken() !== from) {
            // Signed out or switched account meanwhile: revoke the session nobody holds.
            void api.logout(to).catch(() => undefined);
            return "unavailable";
          }
          const samePrincipal = response.user.id === user.id && response.user.role === user.role;
          // Other tabs adopt a recorded rotation; a changed account makes them reload it instead.
          if (samePrincipal) recordRotation(from, to);
          storeToken(to, response.localExpiresAt);
          knownToken.current = to;
          if (workspace.current?.token !== from) {
            // The workspace closed meanwhile (for example Authentication unavailable), but this is still
            // the stored session. The server has already revoked `from`: keep `to` for Try again.
            settle(samePrincipal ? to : null);
            return "rotated";
          }
          if (samePrincipal) {
            // Same principal: keep the workspace, its requests and its page state.
            workspace.current = { token: to, user: response.user };
            settle(to);
          } else {
            // The account changed on the server (for example its role): reopen the workspace.
            settle(null);
          }
          const next = begin();
          show({ mode: "signed-in", user: response.user, token: to });
          watch(to, next);
          return "rotated";
        });
      } catch (failure) {
        if (logoutLifetime.current?.signal.aborted) return "unavailable";
        const error = toApiError(failure);
        if (refreshRetryable(error.status)) {
          refreshFailure.current = error;
          return "failed";
        }
        // Refused (401, or another error a retry cannot fix, such as a backend without this route).
        // Without Web Locks another tab may have rotated this token a moment ago: follow it.
        return getStoredToken() !== from && follow() === "rotated" ? "rotated" : "ended";
      } finally {
        settle(null);
        refreshing.current = null;
      }
    })();
    /** Another tab refreshed this session: adopt its token, never another account's. */
    function follow(): RefreshOutcome {
      const stored = getStoredToken();
      const held = workspace.current?.token ?? "";
      return stored && (held === stored || isRotationOf(held, stored)) && adopt(held, stored)
        ? "rotated" : "unavailable";
    }
    refreshing.current = attempt;
    return attempt;
  }, [adopt, begin, show, watch]);

  const endExpired = useCallback((token: string) => {
    if (workspace.current?.token !== token || getStoredToken() !== token) return;
    begin();
    clearToken();
    show({ mode: "signed-out", notice: SESSION_ENDED });
  }, [begin, clearToken, show]);

  const recover = useCallback((token: string) => {
    void refreshSession().then((outcome) => {
      if (outcome === "rotated") return;
      const error = refreshFailure.current;
      if (outcome === "failed" && error && workspace.current?.token === token && getStoredToken() === token) {
        // Not refused, just not confirmed: keep the token and offer a retry (the grace period still applies).
        begin();
        show({ mode: "unavailable", error });
        return;
      }
      endExpired(token);
    });
  }, [begin, endExpired, refreshSession, show]);
  useEffect(() => { recoverRef.current = recover; }, [recover]);

  const checkSession = useCallback(() => {
    const token = workspace.current?.token;
    if (!token) return;
    void api.me(token).then(() => undefined, (failure: unknown) => {
      if (toApiError(failure).status === 401) recoverRef.current(token);
    });
  }, []);

  // Proactive refresh shortly before expiry, only for a user active recently: an idle
  // session still expires (and the 24 h grace period still lets a returning user in).
  const signedIn = snapshot.mode === "signed-in";
  useEffect(() => {
    if (!signedIn) return;
    lastActivity.current = Date.now();
    let lastCheck = 0;
    const check = () => {
      const token = workspace.current?.token;
      if (!token || !refreshDue(Date.now(), getStoredExpiry(), lastActivity.current)) return;
      void refreshSession({ proactive: true }).then((outcome) => {
        if (outcome === "ended") endExpired(token);
      });
    };
    const active = () => {
      lastActivity.current = Date.now();
      if (lastActivity.current - lastCheck < 60_000) return;
      lastCheck = lastActivity.current;
      check();
    };
    const visible = () => {
      if (document.visibilityState === "visible") check();
    };
    const timer = window.setInterval(check, 60_000);
    window.addEventListener("pointerdown", active, { capture: true, passive: true });
    window.addEventListener("keydown", active, { capture: true, passive: true });
    window.addEventListener("wheel", active, { capture: true, passive: true });
    document.addEventListener("visibilitychange", visible);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("pointerdown", active, { capture: true });
      window.removeEventListener("keydown", active, { capture: true });
      window.removeEventListener("wheel", active, { capture: true });
      document.removeEventListener("visibilitychange", visible);
    };
  }, [signedIn, endExpired, refreshSession]);

  // An upload's token is checked only once its whole body has arrived: a session that ends
  // during a long upload would refuse the file. Start uploads near expiry with a fresh session.
  // Starting an upload is activity. A refresh would still revoke another upload in flight, so it waits.
  useEffect(() => prepareUploads(async () => {
    const token = workspace.current?.token;
    if (!token || !refreshBeforeUpload(Date.now(), getStoredExpiry())) return;
    const outcome = await refreshSession({ proactive: true });
    if (outcome === "failed") {
      throw new ApiError(refreshFailure.current?.status ?? 0, "UPLOAD_REFRESH_FAILED", "Could not renew your session. Try uploading the file again.");
    }
    if (outcome !== "ended") return;
    endExpired(token);
    // Do not send the file at all: it would be refused only after its whole body.
    throw new DOMException("The session ended before the upload.", "AbortError");
  }), [endExpired, refreshSession]);

  const signIn = useCallback((email: string, password: string, signal: AbortSignal) =>
    authenticate((requestSignal) => api.login(email, password, requestSignal), signal), [authenticate]);

  const acceptInvitation = useCallback((token: string, fullName: string, password: string, signal: AbortSignal) =>
    authenticate((requestSignal) => api.acceptInvitation(token, fullName, password, requestSignal), signal), [authenticate]);

  const signOut = useCallback(async (destination?: "signin") => {
    // Use the identity this UI observed, even after /me closed its workspace.
    const token = knownToken.current;
    const revocation = logoutLifetime.current;
    const signal = begin();
    reviewDrafts.current.clear();
    draftOwner.current = null;
    resetWorkspaceRoute();
    const stored = getStoredToken();
    if (token && stored === token) {
      try {
        window.localStorage.setItem(LOGOUT_KEY, crypto.getRandomValues(new Uint32Array(4)).join("-"));
      } catch {
        // Token removal and server revocation still run if the marker cannot be written.
      }
      clearToken();
    }
    const replacement = getStoredToken();
    if (replacement && replacement !== token) retrySession();
    else show({ mode: "signed-out", notice: "Signed out locally." });
    if (!token || !revocation) return;

    const result = await endSession(token, revocation.signal, destination !== "signin")
      .catch(() => null);
    if (signal.aborted || !result) return;
    const current = getStoredToken();
    if (current && current !== token) retrySession();
    else if (current) show({ mode: "signed-out", notice: "Signed out here. Browser storage could not be cleared." });
    else show(result);
  }, [begin, clearToken, retrySession, show]);

  const value = useMemo<SessionState>(() => {
    const user = snapshot.mode === "signed-in" ? snapshot.user : null;
    const role = user?.role ?? (snapshot.mode === "open" ? "administrator" : null);
    return {
      mode: snapshot.mode, user, role,
      hasRetainedToken: Boolean(knownToken.current),
      canManage: role !== null && canManage(role),
      reviewerName: user ? user.full_name || user.email : "anonymous",
      signIn, acceptInvitation, signOut, retrySession, refreshSession, checkSession, workspaceKey,
      reviewDrafts: reviewDrafts.current,
      error: snapshot.mode === "unavailable" ? snapshot.error : null,
      notice: snapshot.mode === "signed-out" ? snapshot.notice ?? "" : "",
    };
  }, [snapshot, signIn, acceptInvitation, signOut, retrySession, refreshSession, checkSession, workspaceKey]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionState {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession must be used inside <SessionProvider>");
  return value;
}
