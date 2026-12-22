/**
 * Invitation form (USR-5, NFR-11), shared by the Users page and the dataset
 * members panel. When the server sends email, the invitation is emailed and the
 * single-use link shown once is a fallback; otherwise the inviter delivers it.
 */
import { useState } from "react";

import { api, toApiError, type ApiError } from "../lib/api";
import { formatDateTime } from "../lib/format";
import { invitableRoles, invitationEmailed, invitationLink, needsMembership } from "../lib/members";
import { ROLE_LABEL } from "../lib/search";
import { useSession } from "../lib/session";
import type { InvitationCreated, UserRole } from "../types";
import { Dialog, ErrorNotice, Icon, Notice } from "./ui";

export function InviteDialog({
  onClose,
  onInvited,
  initialEmail = "",
  membershipStep,
}: {
  /** Must be stable: the dialog restores focus whenever it changes. */
  onClose: () => void;
  onInvited?: () => void;
  initialEmail?: string;
  /** What the inviter still has to do, for a role that needs a dataset membership. */
  membershipStep?: string;
}) {
  const session = useSession();
  const roles = invitableRoles(session.role);
  const [email, setEmail] = useState(initialEmail);
  const [role, setRole] = useState<UserRole>("annotator");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [created, setCreated] = useState<InvitationCreated | null>(null);
  const [copied, setCopied] = useState(false);

  const link = created ? invitationLink(window.location, created.token) : "";

  async function send() {
    // Enter in the e-mail field submits the form even while the Create button is disabled.
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const invitation = await api.createInvitation(email.trim(), role);
      setCreated(invitation);
      onInvited?.();
    } catch (failure) {
      setError(toApiError(failure));
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  if (created) {
    const emailed = invitationEmailed(created);
    return (
      <Dialog
        title={emailed ? "Invitation sent" : "Invitation created"}
        onClose={onClose}
        actions={
          <button type="button" className="btn btn-primary" onClick={onClose}>
            Done
          </button>
        }
      >
        <div className="stack">
          {emailed ? (
            <p>
              An invitation email is on its way to <strong>{created.email}</strong> ({ROLE_LABEL[created.role]}).
              If it does not arrive, send them this link instead. It works once and expires on{" "}
              {formatDateTime(created.expires_at)} (48 hours).
            </p>
          ) : (
            <p>
              Send this link to <strong>{created.email}</strong> ({ROLE_LABEL[created.role]}). It works once and
              expires on {formatDateTime(created.expires_at)} (48 hours).
            </p>
          )}
          <div className="copy-box">
            <code className="copy-box__text">{link}</code>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void copy()}>
              <Icon name="copy" size={14} />
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
          {emailed ? (
            <p className="muted small">This link is shown only once.</p>
          ) : (
            <Notice tone="warning">
              This server does not send emails, so share the link yourself. It is shown only once.
            </Notice>
          )}
          {membershipStep && needsMembership(created.role) ? <p className="muted small">{membershipStep}</p> : null}
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog
      title="Invite user"
      onClose={onClose}
      busy={busy}
      actions={
        <>
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!email.trim() || busy}
            onClick={() => void send()}
          >
            {busy ? "Creating…" : "Create invitation"}
          </button>
        </>
      }
    >
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (email.trim()) void send();
        }}
      >
        <div className="field">
          <label htmlFor="invite-email">Email</label>
          <input
            id="invite-email"
            className="input"
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="name@company.com"
          />
        </div>
        <div className="stack-sm">
          <span className="label">Role</span>
          <div className="chips-row" role="radiogroup" aria-label="Role">
            {roles.map((item) => (
              <button
                key={item}
                type="button"
                role="radio"
                aria-checked={role === item}
                className={role === item ? "pill is-on" : "pill"}
                onClick={() => setRole(item)}
              >
                {ROLE_LABEL[item]}
              </button>
            ))}
          </div>
          <span className="muted small">Roles are global: the same role applies to every dataset.</span>
        </div>
        {error ? <ErrorNotice error={error} title="The invitation was not created" /> : null}
      </form>
    </Dialog>
  );
}
