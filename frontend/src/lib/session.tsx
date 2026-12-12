import type { ReactNode } from "react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import type { LoginResponse, User, UserRole } from "../types";
import {
  api, beginTokenRotation, getStoredToken, setWorkspaceSession, storeToken, TOKEN_STORAGE_KEY,
  toApiError, watchSessionUnauthorized, type ApiError,
} from "./api";
import { canManage } from "./search";
import { resetWorkspaceRoute } from "./router";
import { endSession, monitorSession, resolveSession, SESSION_ENDED, type SessionSnapshot } from "./sessionLifecycle";

export interface ReviewDraft {
  startText: string;
  endText: string;
  note: string;
}

/** rotated: a new token is in use · ended: the server refused (sign in again) · unavailable: not attempted or not confirmed. */
export type RefreshOutcome = "rotated" | "ended" | "unavailable";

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
  /** Rotates the session token in place; the workspace and its requests stay open. */
  refreshSession: () => Promise<RefreshOutcome>;
  workspaceKey: number;
  reviewDrafts: Map<string, ReviewDraft>;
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
  const reviewDrafts = useRef(new Map<string, ReviewDraft>());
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

  // Assigned below: refreshes a refused workspace token, and signs out only if that fails.
  const recoverRef = useRef<(token: string) => void>(() => undefined);

  const observe = useCallback((token: string, signal: AbortSignal, result: SessionSnapshot) => {
    if (signal.aborted || getStoredToken() !== token) return;
    if (token && result.mode === "signed-out" && workspace.current?.token === token) {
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

  const retrySession = useCallback(() => {
    const signal = begin();
    const token = getStoredToken();
    knownToken.current = token;
    show({ mode: "loading" });
    void resolveSession(signal, token).then(async (result) => {
      if (signal.aborted || getStoredToken() !== token) return;
      if (token && result.mode === "signed-out") {
        // The stored session may have expired while no tab was open: try the server's grace period.
        const renewed = await api.refresh(token, signal).catch(() => null);
        if (signal.aborted || getStoredToken() !== token) {
          if (renewed) void api.logout(renewed.access_token).catch(() => undefined);
          return;
        }
        if (renewed) {
          storeToken(renewed.access_token, renewed.expires_at);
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
  }, [begin, clearToken, retrySession, show, syncDrafts]);

  const authenticate = useCallback(async (
    request: (signal: AbortSignal) => Promise<LoginResponse>, pageSignal: AbortSignal,
  ) => {
    const token = getStoredToken();
    // A fresh sign-in takes precedence over a pending logout acknowledgement.
    const current = snapshot.mode === "signed-out" ? begin() : operation.current?.signal;
    const signal = current ? AbortSignal.any([current, pageSignal]) : pageSignal;
    const response = await request(signal);
    signal.throwIfAborted();
    if (getStoredToken() !== token) throw new DOMException("Session changed", "AbortError");
    storeToken(response.access_token, response.expires_at);
    const next = begin();
    knownToken.current = response.access_token;
    show({ mode: "signed-in", user: response.user, token: response.access_token });
    watch(response.access_token, next);
  }, [begin, show, snapshot.mode, watch]);

  const refreshing = useRef<Promise<RefreshOutcome> | null>(null);
  const refreshSession = useCallback((): Promise<RefreshOutcome> => {
    if (refreshing.current) return refreshing.current;
    const from = workspace.current?.token;
    const user = workspace.current?.user;
    if (!from || !user || getStoredToken() !== from) return Promise.resolve("unavailable");
    const settle = beginTokenRotation(from);
    const attempt = (async (): Promise<RefreshOutcome> => {
      try {
        const response = await api.refresh(from, logoutLifetime.current?.signal);
        const to = response.access_token;
        if (getStoredToken() !== from || workspace.current?.token !== from) {
          // Signed out or switched account meanwhile: revoke the session nobody holds.
          void api.logout(to).catch(() => undefined);
          return "unavailable";
        }
        storeToken(to, response.expires_at);
        knownToken.current = to;
        if (response.user.id === user.id && response.user.role === user.role) {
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
      } catch (failure) {
        return toApiError(failure).status === 401 ? "ended" : "unavailable";
      } finally {
        settle(null);
        refreshing.current = null;
      }
    })();
    refreshing.current = attempt;
    return attempt;
  }, [begin, show, watch]);

  const recover = useCallback((token: string) => {
    void refreshSession().then((outcome) => {
      if (outcome === "rotated") return;
      if (workspace.current?.token !== token || getStoredToken() !== token) return;
      begin();
      clearToken();
      show({ mode: "signed-out", notice: SESSION_ENDED });
    });
  }, [begin, clearToken, refreshSession, show]);
  useEffect(() => { recoverRef.current = recover; }, [recover]);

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
      signIn, acceptInvitation, signOut, retrySession, refreshSession, workspaceKey,
      reviewDrafts: reviewDrafts.current,
      error: snapshot.mode === "unavailable" ? snapshot.error : null,
      notice: snapshot.mode === "signed-out" ? snapshot.notice ?? "" : "",
    };
  }, [snapshot, signIn, acceptInvitation, signOut, retrySession, refreshSession, workspaceKey]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionState {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession must be used inside <SessionProvider>");
  return value;
}
