/**
 * Sign in, password reset and invitation acceptance (USR-1, USR-5, USR-6,
 * NFR-11, NFR-14; Design Description v1.2, 5.2).
 */
import type { FormEvent, ReactNode } from "react";
import { useEffect, useRef, useState } from "react";

import { Brand } from "../components/Shell";
import { ErrorNotice, Frame, Icon } from "../components/ui";
import { canEmailResetLinks, newPasswordError, resetRequestErrorMessage } from "../lib/account";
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

/**
 * NFR-14: one neutral message, whether or not the email exists. A locked account
 * gets the same answer from the server, so the message mentions the block too.
 */
function signInMessage(code: string, fallback: string): string {
  switch (code) {
    case "INVALID_CREDENTIALS":
    case "INVALID_EMAIL":
    case "VALIDATION_ERROR":
      return "Email or password is not correct. Too many failed attempts can temporarily block sign-in. Please try again later.";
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

/** Without email delivery, recovery goes through an Administrator-generated link. */
function AdministratorResetHelp() {
  return (
    <p className="muted">
      Password recovery links are generated by an <strong>Administrator</strong>. Ask them to
      open <strong>Users</strong> and use <strong>Reset password</strong> on your account; they
      will share a single-use link with you. It expires after 30 minutes and sets a new
      password of at least 8 characters. Changing the password signs out every existing
      session of the account.
    </p>
  );
}

/**
 * USR-6. When the server emails reset links, the person asks for one here; the answer is
 * the same whether or not the account exists (NFR-14). Otherwise an Administrator generates it.
 */
export function ForgotPasswordPage() {
  const request = useAccountRequest();
  const [emailDelivery, setEmailDelivery] = useState<boolean | null>(null);
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  const [sentTo, setSentTo] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api.getPublicHealth(controller.signal).then(
      (health) => setEmailDelivery(canEmailResetLinks(health.email_delivery)),
      () => {
        // Unknown capability: show the Administrator route, which always works.
        if (!controller.signal.aborted) setEmailDelivery(false);
      },
    );
    return () => controller.abort();
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (request.current || busy) return;
    setError("");
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    const address = email.trim();
    try {
      await api.requestPasswordReset(address, controller.signal);
      controller.signal.throwIfAborted();
      setSentTo(address);
    } catch (failure) {
      if (controller.signal.aborted) return;
      const apiError = toApiError(failure);
      if (apiError.code === "EMAIL_DELIVERY_UNAVAILABLE") setEmailDelivery(false);
      else setError(resetRequestErrorMessage(apiError));
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  if (sentTo) {
    return (
      <AuthLayout>
        <div className="stack" role="status">
          <Icon name="check" size={28} className="accent" />
          <h2>Check your email</h2>
          <p className="muted">
            If an account exists for <strong>{sentTo}</strong>, a password reset link is on its way.
            It works once and expires 30 minutes after your request. Check your spam folder if it
            does not arrive within a few minutes.
          </p>
          <a className="btn btn-secondary align-start" href="#/signin">
            Back to sign in
          </a>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      {emailDelivery ? (
        <form className="stack" onSubmit={(event) => void submit(event)}>
          <h2>Forgot your password?</h2>
          <p className="muted">
            Enter the email address of your account. We will send you a single-use link to choose a
            new password.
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
              disabled={busy}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="name@company.com"
            />
          </div>
          <FieldError message={error} />
          <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
            {busy ? "Sending…" : "Send reset link"}
          </button>
          <a className="btn btn-ghost align-start" href="#/signin">
            Back to sign in
          </a>
        </form>
      ) : (
        <div className="stack">
          <h2>Forgot your password?</h2>
          {emailDelivery === null ? (
            <p className="muted" role="status">Checking how this server delivers reset links…</p>
          ) : (
            <>
              <AdministratorResetHelp />
              <p className="muted small">
                This server does not send password-reset emails, so the link is shown once to the
                Administrator, who shares it with you.
              </p>
            </>
          )}
          <a className="btn btn-secondary align-start" href="#/signin">
            Back to sign in
          </a>
        </div>
      )}
    </AuthLayout>
  );
}

/**
 * Redeems a single-use reset link (`#/reset-password/<token>`), emailed or generated by an
 * Administrator.  The server burns the token, applies the shared
 * >= 8-character policy, and revokes every active session of the account.
 */
export function ResetPasswordPage({ token }: { token: string }) {
  const request = useAccountRequest();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (request.current || busy) return;
    setError("");
    const problem = newPasswordError(password, confirm);
    if (problem) {
      setError(problem);
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      await api.confirmPasswordReset(token, password, controller.signal);
      controller.signal.throwIfAborted();
      setDone(true);
      setPassword("");
      setConfirm("");
    } catch (failure) {
      if (controller.signal.aborted) return;
      const apiError = toApiError(failure);
      if (apiError.code === "INVALID_RESET_TOKEN") {
        setInvalid(true);
      } else {
        setError(apiError.message);
      }
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  if (done) {
    return (
      <AuthLayout>
        <div className="stack">
          <Icon name="check" size={28} className="accent" />
          <h2>Password updated</h2>
          <p className="muted">
            Your password was changed and every existing session was signed out. Sign in with
            your new password to continue.
          </p>
          <a className="btn btn-primary align-start" href="#/signin">
            Go to sign in
          </a>
        </div>
      </AuthLayout>
    );
  }

  if (invalid) {
    return (
      <AuthLayout>
        <div className="stack">
          <Icon name="clock" size={28} className="accent" />
          <h2>This reset link is not valid</h2>
          <p className="muted">
            Reset links work once and expire after 30 minutes. If you still need to change your
            password, get a new link.
          </p>
          <a className="btn btn-primary align-start" href="#/forgot-password">
            Get a new link
          </a>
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
        <div className="kicker">Password reset</div>
        <h2>Choose a new password</h2>
        <p className="muted">
          Use at least 8 characters. Saving signs out every existing session of your account.
        </p>
        <div className="field">
          <label htmlFor="reset-password">New password</label>
          <input
            id="reset-password"
            className="input"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            maxLength={200}
            value={password}
            disabled={busy}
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
            minLength={8}
            maxLength={200}
            value={confirm}
            disabled={busy}
            onChange={(event) => setConfirm(event.target.value)}
          />
        </div>
        <FieldError message={error} />
        <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
          {busy ? "Saving…" : "Set new password"}
        </button>
        <a className="btn btn-ghost align-start" href="#/signin">
          Back to sign in
        </a>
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
    if (password.length < 8) {
      setError("The password must have at least 8 characters.");
      return;
    }
    if (password !== confirm) {
      setError("The two passwords are different.");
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
      else setError(apiError.message);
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
            Invitation links can only be used once. Ask your administrator to send you a new one.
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
        <div className="muted small">At least 8 characters.</div>
        <FieldError message={error} />
        <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
          {busy ? "Creating account…" : "Set password and continue"}
        </button>
      </form>
    </AuthLayout>
  );
}
