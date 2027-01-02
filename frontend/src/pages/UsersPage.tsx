/**
 * Users (USR-2, USR-4, USR-5; Design Description v1.2, 5.5).
 *
 * Wired to the Sprint 3 auth API: the user list (Administrators only),
 * invitations, role changes and deactivation (USR-7). The invitation is emailed
 * when the server sends emails; the link is shown once either way. Dataset
 * membership is managed on each dataset page.
 */
import { useCallback, useState } from "react";

import { InviteDialog } from "../components/InviteDialog";
import { Dialog, ErrorNotice, Icon, Loading, Notice, PageHeader } from "../components/ui";
import { passwordResetLink } from "../lib/account";
import { api, toApiError, type ApiError } from "../lib/api";
import { formatDate, formatDateTime } from "../lib/format";
import { useApiData } from "../lib/hooks";
import { ROLE_LABEL } from "../lib/search";
import { useSession } from "../lib/session";
import { accountChangeBlocked, ASSIGNABLE_ROLES, canListUsers, roleChangeSummary, userUpdateErrorMessage } from "../lib/users";
import type { PasswordResetLink, User, UserRole } from "../types";

/** Which account change is being confirmed. */
type AccountChange = { user: User; kind: "role"; role: UserRole } | { user: User; kind: "active" };

export function UsersPage() {
  const session = useSession();
  const isAdmin = session.role === "administrator";
  // Dataset Administrators see their level and below, read-only (the API filters the list).
  const canList = canListUsers(session.role);
  const users = useApiData(
    (signal) => (canList ? api.listUsers(signal) : Promise.resolve(null)),
    [canList],
  );
  const [inviting, setInviting] = useState(false);
  const closeInvite = useCallback(() => setInviting(false), []);
  const [resetLink, setResetLink] = useState<PasswordResetLink | null>(null);
  const [resetFor, setResetFor] = useState<User | null>(null);
  const [resetBusyId, setResetBusyId] = useState<number | null>(null);
  const [resetError, setResetError] = useState<ApiError | null>(null);
  const [resetCopied, setResetCopied] = useState(false);
  const [resetCopyError, setResetCopyError] = useState(false);
  const [change, setChange] = useState<AccountChange | null>(null);
  const [changeBusy, setChangeBusy] = useState(false);
  const [changeError, setChangeError] = useState<string | null>(null);
  const [changed, setChanged] = useState("");
  const viewer = { role: session.role, userId: session.user?.id ?? null };

  const actionPending = resetBusyId !== null || changeBusy || inviting || !!change || !!resetLink;

  function openChange(next: AccountChange) {
    setChangeError(null);
    setChanged("");
    setChange(next);
  }

  function closeChange() {
    if (!changeBusy) setChange(null);
  }

  async function applyChange() {
    if (!change || changeBusy) return;
    const { user } = change;
    const name = user.full_name || user.email;
    setChangeBusy(true);
    setChangeError(null);
    try {
      const updated = await api.updateUser(
        user.id,
        change.kind === "role" ? { role: change.role } : { is_active: !user.is_active },
      );
      users.updateData((current) => current?.map((row) => row.id === updated.id ? updated : row) ?? null);
      if (change.kind === "role") {
        setChanged(`${name} is now ${updated.role === "dataset_admin" ? "a" : "an"} ${ROLE_LABEL[updated.role]}.`);
      } else {
        setChanged(
          updated.is_active
            ? `${name} can sign in again.`
            : `${name} is deactivated and was signed out everywhere.`,
        );
      }
      setChange(null);
      users.reload();
    } catch (failure) {
      setChangeError(userUpdateErrorMessage(toApiError(failure)));
    } finally {
      setChangeBusy(false);
    }
  }

  async function generateReset(user: User) {
    if (resetBusyId !== null) return;
    setResetError(null);
    setResetBusyId(user.id);
    try {
      const link = await api.createPasswordResetLink(user.id);
      setResetFor(user);
      setResetLink(link);
      setResetCopied(false);
      setResetCopyError(false);
    } catch (failure) {
      setResetError(toApiError(failure));
    } finally {
      setResetBusyId(null);
    }
  }

  async function copyReset() {
    if (!resetLink) return;
    try {
      await navigator.clipboard.writeText(passwordResetLink(window.location, resetLink.token));
      setResetCopied(true);
      setResetCopyError(false);
    } catch {
      setResetCopied(false);
      setResetCopyError(true);
    }
  }

  return (
    <div className="page page--wide">
      <PageHeader
        kicker="Administration"
        title="Users"
        subtitle={
          canList
            ? users.data
              ? `${users.data.length} ${users.data.length === 1 ? "account" : "accounts"}${
                  isAdmin ? "" : " · Dataset Administrators and Annotators"
                }`
              : "Loading accounts…"
            : "Invite Annotators and Dataset Administrators to work on your datasets."
        }
        actions={
          <button type="button" className="btn btn-primary" disabled={actionPending} onClick={() => setInviting(true)}>
            <Icon name="plus" />
            Invite user
          </button>
        }
      />

      {canList ? (
        <>
          {users.error ? <ErrorNotice error={users.error} onRetry={users.reload} /> : null}
          {resetError ? <ErrorNotice error={resetError} title="Password reset link was not created" /> : null}
          {changed ? <p className="small" role="status">{changed}</p> : null}
          {users.loading && !users.data ? <Loading /> : null}
          {users.data ? (
            users.data.length > 0 ? (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>User</th>
                      <th>Role</th>
                      <th>Status</th>
                      <th>Member since</th>
                      {isAdmin ? <th>Actions</th> : null}
                    </tr>
                  </thead>
                  <tbody>
                    {users.data.map((user) => {
                      const blocked = accountChangeBlocked(viewer, user);
                      const name = user.full_name || user.email;
                      return (
                        <tr key={user.id}>
                          <td>
                            <div className="stack-xs user-identity">
                              <span className="strong">{user.full_name}</span>
                              <span className="muted small">{user.email}</span>
                            </div>
                          </td>
                          <td>{ROLE_LABEL[user.role]}</td>
                          <td>
                            <span className={user.is_active ? "chip chip--done" : "chip chip--failed"}>
                              {user.is_active ? "Active" : "Deactivated"}
                            </span>
                          </td>
                          <td className="muted">{formatDate(user.created_at)}</td>
                          {isAdmin ? (
                            <td>
                              <div className="chips-row">
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  disabled={blocked !== null || actionPending || users.loading}
                                  title={blocked ?? "Change this user's role"}
                                  aria-label={`Change role of ${name}`}
                                  onClick={() => openChange({ user, kind: "role", role: user.role })}
                                >
                                  Change role
                                </button>
                                <button
                                  type="button"
                                  className={user.is_active ? "btn btn-danger btn-sm" : "btn btn-secondary btn-sm"}
                                  disabled={blocked !== null || actionPending || users.loading}
                                  title={
                                    blocked ??
                                    (user.is_active ? "Block sign-in and end every session" : "Allow sign-in again")
                                  }
                                  aria-label={`${user.is_active ? "Deactivate" : "Reactivate"} ${name}`}
                                  onClick={() => openChange({ user, kind: "active" })}
                                >
                                  {user.is_active ? "Deactivate" : "Reactivate"}
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  disabled={!user.is_active || actionPending || users.loading}
                                  title={
                                    user.is_active
                                      ? "Generate a single-use password reset link"
                                      : "This account is deactivated"
                                  }
                                  onClick={() => void generateReset(user)}
                                >
                                  {resetBusyId === user.id ? "Generating…" : "Reset password"}
                                </button>
                              </div>
                            </td>
                          ) : null}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <Notice>
                No accounts to show.
              </Notice>
            )
          ) : null}
        </>
      ) : (
        <Notice>The list of users is visible to Administrators and Dataset Administrators only.</Notice>
      )}

      <p className="muted small">
        Open a dataset to add members. Invited users can be added after they create their account.
        {isAdmin
          ? " Another Administrator has to change your own role or deactivate you."
          : " Only Administrators change roles, deactivate accounts or create password reset links."}
      </p>

      {inviting ? <InviteDialog onClose={closeInvite} onInvited={() => users.reload()} /> : null}
      {change ? (
        <Dialog
          title={
            change.kind === "role"
              ? `Change role of ${change.user.full_name || change.user.email}`
              : `${change.user.is_active ? "Deactivate" : "Reactivate"} ${change.user.full_name || change.user.email}?`
          }
          onClose={closeChange}
          busy={changeBusy}
          actions={
            <>
              <button type="button" className="btn btn-ghost" disabled={changeBusy} onClick={closeChange}>
                Cancel
              </button>
              <button
                type="button"
                className={change.kind === "active" && change.user.is_active ? "btn btn-danger" : "btn btn-primary"}
                disabled={changeBusy || (change.kind === "role" && change.role === change.user.role)}
                onClick={() => void applyChange()}
              >
                {changeBusy
                  ? "Saving…"
                  : change.kind === "role"
                    ? "Save role"
                    : change.user.is_active
                      ? "Deactivate account"
                      : "Reactivate account"}
              </button>
            </>
          }
        >
          <div className="stack">
            <p className="muted">{change.user.email}</p>
            {change.kind === "role" ? (
              <>
                <div className="chips-row" role="radiogroup" aria-label="Role">
                  {ASSIGNABLE_ROLES.map((item) => (
                    <button
                      key={item}
                      type="button"
                      role="radio"
                      aria-checked={change.role === item}
                      className={change.role === item ? "pill is-on" : "pill"}
                      disabled={changeBusy}
                      onClick={() => setChange({ ...change, role: item })}
                    >
                      {ROLE_LABEL[item]}
                    </button>
                  ))}
                </div>
                <p className="muted small">{roleChangeSummary(change.user, change.role)}</p>
              </>
            ) : change.user.is_active ? (
              <p>
                They will be signed out everywhere and can no longer sign in. Their dataset memberships and
                review decisions are kept, so you can reactivate the account later.
              </p>
            ) : (
              <p>They can sign in again with their current password, and find the datasets they were a member of.</p>
            )}
            {changeError ? (
              <div className="field-error" role="alert">
                {changeError}
              </div>
            ) : null}
          </div>
        </Dialog>
      ) : null}
      {resetLink && resetFor ? (
        <Dialog
          title="Password reset link"
          onClose={() => {
            setResetLink(null);
            setResetFor(null);
          }}
          actions={
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                setResetLink(null);
                setResetFor(null);
              }}
            >
              Done
            </button>
          }
        >
          <div className="stack">
            <p>
              Share this link with <strong>{resetFor.email}</strong>. It can be used once and expires on{" "}
              {formatDateTime(resetLink.expires_at)}.
            </p>
            <div className="copy-box">
              <code className="copy-box__text">
                {passwordResetLink(window.location, resetLink.token)}
              </code>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => void copyReset()}>
                <Icon name="copy" size={14} />
                {resetCopied ? "Copied" : "Copy"}
              </button>
            </div>
            {resetCopyError ? <p className="field-error" role="alert">Could not copy the link. Select it above and copy it manually.</p> : null}
            <Notice tone="warning">
              This link is shown only once and is not emailed automatically. Setting a new password
              signs out all active sessions for this account.
            </Notice>
          </div>
        </Dialog>
      ) : null}
    </div>
  );
}
