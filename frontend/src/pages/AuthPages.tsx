/**
 * Sign in, password reset and invitation acceptance (USR-1, USR-5, USR-6,
 * NFR-11, NFR-14; Design Description v1.2, 5.2).
 */
import type { FormEvent, ReactNode } from "react";
import { useEffect, useRef, useState } from "react";

import { Brand } from "../components/Shell";
import { ErrorNotice, Frame, Icon } from "../components/ui";
import { api, toApiError } from "../lib/api";
import { navigate } from "../lib/router";
import { useSession } from "../lib/session";

function AuthLayout({ children }: { children: ReactNode }) {
  const { hasRetainedToken, signOut, notice } = useSession();
  return (
    <div className="auth-screen">
      <div className="auth-card">
        <Brand large />
        <Frame className="auth-frame">
          {notice && <p className="muted" role="status">{notice}</p>}
          {children}
          {hasRetainedToken && (
            <button className="btn btn-secondary" onClick={() => void signOut()}>Sign out</button>
          )}
        </Frame>
      </div>
    </div>
  );
}

function FieldError({ message }: { message: string }) {
  if (!message) return null;
  return (
    <div className="field-error" role="alert">
      <Icon name="info" size={16} />
      {message}
    </div>
  );
}

/** NFR-14: one neutral message, whether or not the email exists. */
function signInMessage(code: string, fallback: string): string {
  switch (code) {
    case "INVALID_CREDENTIALS":
    case "INVALID_EMAIL":
    case "VALIDATION_ERROR":
      return "Email or password is not correct.";
    case "ACCOUNT_LOCKED":
      return "Too many failed attempts. Sign-in is blocked for 15 minutes.";
    case "ACCOUNT_DISABLED":
      return "This account has been deactivated. Contact your administrator.";
    default:
      return fallback;
  }
}

function useAccountRequest() {
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  return request;
}

export function SignInPage() {
  const session = useSession();
  const request = useAccountRequest();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (request.current) return;
    setError("");
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      await session.signIn(email.trim(), password, controller.signal);
    } catch (failure) {
      if (controller.signal.aborted) return;
      const apiError = toApiError(failure);
      setError(signInMessage(apiError.code, apiError.message));
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <AuthLayout>
      <form className="stack" onSubmit={(event) => void submit(event)}>
        <h2>Sign in</h2>
        <div className="field">
          <label htmlFor="signin-email">Email</label>
          <input
            id="signin-email"
            className="input"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="name@company.com"
          />
        </div>
        <div className="field">
          <label htmlFor="signin-password">Password</label>
          <input
            id="signin-password"
            className="input"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </div>
        <FieldError message={error} />
        <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <a className="btn btn-ghost align-start" href="#/forgot-password">
          Forgot password?
        </a>
        {session.mode === "open" ? (
          <a className="btn btn-ghost align-start" href="#/">
            Continue without an account (development mode)
          </a>
        ) : null}
      </form>
    </AuthLayout>
  );
}

export function SessionUnavailablePage() {
  const { error, retrySession, signOut } = useSession();
  return (
    <AuthLayout>
      <div className="stack">
        <h2>Authentication unavailable</h2>
        {error ? (
          <ErrorNotice
            error={error}
            title={error.status === 403 ? "Access denied" : "Could not verify access"}
            onRetry={retrySession}
          />
        ) : null}
        <a className="btn btn-ghost align-start" href="#/signin" onClick={() => void signOut("signin")}>
          Go to sign in
        </a>
      </div>
    </AuthLayout>
  );
}

/** Mirrors the server's password policy (backend `_enforce_password_policy`). */
const PASSWORD_MIN_LENGTH = 8;
const PASSWORD_MAX_LENGTH = 200;
/** Mirrors backend `PASSWORD_RESET_TOKEN_LIFETIME`. */
const RESET_LINK_MINUTES = 30;

/** Checks a new password and its confirmation; returns the message to show, or "". */
function newPasswordProblem(password: string, confirm: string): string {
  if (password.length < PASSWORD_MIN_LENGTH) {
    return `The password must have at least ${PASSWORD_MIN_LENGTH} characters.`;
  }
  if (password.length > PASSWORD_MAX_LENGTH) {
    return `The password must have at most ${PASSWORD_MAX_LENGTH} characters.`;
  }
  if (password !== confirm) return "The two passwords are different.";
  return "";
}

function passwordPolicyMessage(code: string, fallback: string): string {
  if (code === "PASSWORD_TOO_SHORT") return `The password must have at least ${PASSWORD_MIN_LENGTH} characters.`;
  if (code === "PASSWORD_TOO_LONG") return `The password must have at most ${PASSWORD_MAX_LENGTH} characters.`;
  return fallback;
}

/** USR-6, NFR-14: the confirmation is the same whether or not the email has an account. */
export function ForgotPasswordPage() {
  const request = useAccountRequest();
  const [email, setEmail] = useState("");
  const [sentTo, setSentTo] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (request.current) return;
    setError("");
    const address = email.trim();
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      await api.requestPasswordReset(address, controller.signal);
      controller.signal.throwIfAborted();
      setSentTo(address);
    } catch (failure) {
      if (controller.signal.aborted) return;
      const apiError = toApiError(failure);
      setError(apiError.code === "INVALID_EMAIL" ? "Enter a valid email address." : apiError.message);
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  if (sentTo) {
    return (
      <AuthLayout>
        <div className="stack">
          <Icon name="info" size={28} className="accent" />
          <h2>Reset link requested</h2>
          <p className="muted" role="status">
            If <strong>{sentTo}</strong> belongs to an account, a link to choose a new password was created.
            It can be used once and expires after {RESET_LINK_MINUTES} minutes.
          </p>
          <p className="muted">
            Email delivery is not available on every installation. If no link reaches you, ask your
            administrator for one.
          </p>
          <button
            type="button"
            className="btn btn-ghost align-start"
            onClick={() => { setSentTo(""); setEmail(""); }}
          >
            Use another email
          </button>
          <a className="btn btn-secondary align-start" href="#/signin">
            Back to sign in
          </a>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      <form className="stack" onSubmit={(event) => void submit(event)}>
        <h2>Reset your password</h2>
        <p className="muted">
          Enter the email you sign in with to request a link for choosing a new password.
        </p>
        <div className="field">
          <label htmlFor="forgot-email">Email</label>
          <input
            id="forgot-email"
            className="input"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="name@company.com"
          />
        </div>
        <FieldError message={error} />
        <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
          {busy ? "Requesting…" : "Request reset link"}
        </button>
        <a className="btn btn-ghost align-start" href="#/signin">
          Back to sign in
        </a>
      </form>
    </AuthLayout>
  );
}

/**
 * Redeems a reset link. The server signs out every session of the account, this tab's
 * included when it belongs to the same person: the session layer then asks to sign in again.
 */
export function ResetPasswordPage({ token }: { token: string }) {
  const session = useSession();
  const request = useAccountRequest();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [state, setState] = useState<"form" | "invalid" | "done">("form");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (request.current) return;
    const problem = newPasswordProblem(password, confirm);
    setError(problem);
    if (problem) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      await api.confirmPasswordReset(token, password, controller.signal);
      controller.signal.throwIfAborted();
      setPassword("");
      setConfirm("");
      setState("done");
      // If the reset account is this tab's, its session was just revoked: sign out now, not at the next check.
      session.checkSession();
    } catch (failure) {
      if (controller.signal.aborted) return;
      const apiError = toApiError(failure);
      if (apiError.code === "INVALID_RESET_TOKEN") setState("invalid");
      else setError(passwordPolicyMessage(apiError.code, apiError.message));
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  if (state === "done") {
    return (
      <AuthLayout>
        <div className="stack">
          <Icon name="check" size={28} className="accent" />
          <h2>Password changed</h2>
          <p className="muted" role="status">
            Your new password is set. For your security, this account was signed out everywhere,
            on every device.
          </p>
          <a className="btn btn-primary align-start" href="#/signin">
            Sign in
          </a>
        </div>
      </AuthLayout>
    );
  }

  if (state === "invalid") {
    return (
      <AuthLayout>
        <div className="stack">
          <Icon name="clock" size={28} className="accent" />
          <h2>This reset link is not valid</h2>
          <p className="muted">
            Reset links work once and expire after {RESET_LINK_MINUTES} minutes. Changing the password also cancels
            every other link sent for the account. Ask for a new link to continue.
          </p>
          <a className="btn btn-primary align-start" href="#/forgot-password">
            Ask for a new link
          </a>
          <a className="btn btn-ghost align-start" href="#/signin">
            Go to sign in
          </a>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      <form className="stack" onSubmit={(event) => void submit(event)}>
        <h2>Choose a new password</h2>
        <div className="field">
          <label htmlFor="reset-password">New password</label>
          <input
            id="reset-password"
            className="input"
            type="password"
            autoComplete="new-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="reset-confirm">Confirm password</label>
          <input
            id="reset-confirm"
            className="input"
            type="password"
            autoComplete="new-password"
            required
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
          />
        </div>
        <div className="muted small">At least {PASSWORD_MIN_LENGTH} characters.</div>
        <FieldError message={error} />
        <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
          {busy ? "Saving…" : "Set new password"}
        </button>
      </form>
    </AuthLayout>
  );
}

export function AcceptInvitePage({ token }: { token: string }) {
  const session = useSession();
  const request = useAccountRequest();
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [invalid, setInvalid] = useState<"" | "expired" | "used" | "invalid">("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (request.current) return;
    setError("");
    const problem = newPasswordProblem(password, confirm);
    if (problem) {
      setError(problem);
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      await session.acceptInvitation(token, fullName.trim(), password, controller.signal);
      controller.signal.throwIfAborted();
      navigate("/");
    } catch (failure) {
      if (controller.signal.aborted) return;
      const apiError = toApiError(failure);
      if (apiError.code === "INVITATION_EXPIRED") setInvalid("expired");
      else if (apiError.code === "INVITATION_ALREADY_USED") setInvalid("used");
      else if (apiError.code === "INVITATION_INVALID") setInvalid("invalid");
      else setError(passwordPolicyMessage(apiError.code, apiError.message));
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  if (invalid) {
    const title =
      invalid === "expired"
        ? "This invitation has expired"
        : invalid === "used"
          ? "This invitation was already used"
          : "This invitation link is not valid";
    return (
      <AuthLayout>
        <div className="stack">
          <Icon name="clock" size={28} className="accent" />
          <h2>{title}</h2>
          <p className="muted">
            Invitation links can be used once and are valid for 48 hours. Ask your administrator to
            send you a new one.
          </p>
          <a className="btn btn-secondary align-start" href="#/signin">
            Go to sign in
          </a>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      <form className="stack" onSubmit={(event) => void submit(event)}>
        <div className="kicker">Invitation</div>
        <h2>Create your account</h2>
        <p className="muted">
          You were invited to VLM Annotate. Your role and email were set by the person who invited
          you; sign in later with that email.
        </p>
        <div className="field">
          <label htmlFor="invite-name">Full name</label>
          <input
            id="invite-name"
            className="input"
            required
            autoComplete="name"
            value={fullName}
            onChange={(event) => setFullName(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="invite-password">New password</label>
          <input
            id="invite-password"
            className="input"
            type="password"
            autoComplete="new-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="invite-confirm">Confirm password</label>
          <input
            id="invite-confirm"
            className="input"
            type="password"
            autoComplete="new-password"
            required
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
          />
        </div>
        <div className="muted small">At least {PASSWORD_MIN_LENGTH} characters.</div>
        <FieldError message={error} />
        <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
          {busy ? "Creating account…" : "Set password and continue"}
        </button>
      </form>
    </AuthLayout>
  );
}
