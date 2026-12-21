/**
 * Dataset members (USR-3, USR-4): list, add an existing account, invite a new one,
 * or remove a member. Shown to Administrators and Dataset Administrators; the
 * removal rules mirror the API, which keeps the person's review decisions.
 */
import { useCallback, useRef, useState, type FormEvent } from "react";

import { api, toApiError, type ApiError } from "../lib/api";
import { formatDate } from "../lib/format";
import { useApiData } from "../lib/hooks";
import { assignableUsers, canRemoveMember, memberErrorMessage, removeMemberErrorMessage } from "../lib/members";
import { ROLE_LABEL } from "../lib/search";
import { useSession } from "../lib/session";
import type { DatasetMember } from "../types";
import { InviteDialog } from "./InviteDialog";
import { Dialog, ErrorNotice, Icon, Loading, Notice } from "./ui";

export function MembersPanel({ datasetId }: { datasetId: number }) {
  const session = useSession();
  const isAdmin = session.role === "administrator";
  const members = useApiData((signal) => api.listMembers(datasetId, signal), [datasetId]);
  // Only Administrators may list accounts; Dataset Administrators type the address.
  const users = useApiData((signal) => (isAdmin ? api.listUsers(signal) : Promise.resolve([])), [isAdmin]);
  const [email, setEmail] = useState("");
  // One operation at a time; which one sets the button labels.
  const [busy, setBusy] = useState<"add" | "remove" | null>(null);
  const [failure, setFailure] = useState<{ email: string; error: ApiError } | null>(null);
  const [added, setAdded] = useState("");
  const [invite, setInvite] = useState<string | null>(null);
  const closeInvite = useCallback(() => setInvite(null), []);
  const [removing, setRemoving] = useState<DatasetMember | null>(null);
  const [removeFailure, setRemoveFailure] = useState<ApiError | null>(null);
  const emailField = useRef<HTMLInputElement>(null);
  const removalOpener = useRef<HTMLButtonElement | null>(null);
  // The removed member's row goes with its Remove button, so focus then goes to the add form.
  const memberGone = useRef(false);
  const viewer = { role: session.role, userId: session.user?.id ?? null };

  const suggestions = assignableUsers(users.data ?? [], members.data ?? []);

  async function add(event: FormEvent) {
    event.preventDefault();
    const target = email.trim();
    if (!target || busy) return;
    setBusy("add");
    setFailure(null);
    setAdded("");
    try {
      const member = await api.addMember(datasetId, target);
      setAdded(`${member.full_name || member.email} can now open this dataset.`);
      setEmail("");
      members.reload();
    } catch (error) {
      setFailure({ email: target, error: toApiError(error) });
    } finally {
      setBusy(null);
    }
  }

  function confirmRemoval(member: DatasetMember) {
    memberGone.current = false;
    setRemoveFailure(null);
    setRemoving(member);
  }

  function closeRemoval() {
    if (!busy) setRemoving(null);
  }

  async function remove(member: DatasetMember) {
    if (busy) return;
    const name = member.full_name || member.email;
    setBusy("remove");
    setRemoveFailure(null);
    setFailure(null);
    setAdded("");
    try {
      await api.removeMember(datasetId, member.user_id);
      setAdded(
        member.role === "administrator"
          ? `${name} is no longer listed as a member. As an Administrator, they still open every dataset.`
          : `${name} was removed from this dataset. Their review decisions are kept.`,
      );
      memberGone.current = true;
      setRemoving(null);
      members.reload();
    } catch (error) {
      const failure = toApiError(error);
      if (failure.code === "MEMBER_NOT_FOUND") {
        // Removed elsewhere in the meantime: the list was out of date.
        setAdded(removeMemberErrorMessage(failure, name));
        memberGone.current = true;
        setRemoving(null);
        members.reload();
      } else {
        setRemoveFailure(failure);
      }
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="stack members" aria-labelledby="members-heading">
      <div className="section-title">
        <h3 id="members-heading">Members</h3>
        <span className="muted tabular">{members.data?.length ?? ""}</span>
      </div>

      <form className="members__form" onSubmit={(event) => void add(event)}>
        <div className="field members__email">
          <label htmlFor="member-email">Email of an existing account</label>
          <input
            id="member-email"
            ref={emailField}
            className="input"
            type="email"
            list={suggestions.length > 0 ? "member-suggestions" : undefined}
            autoComplete="off"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="name@company.com"
          />
          <datalist id="member-suggestions">
            {suggestions.map((user) => (
              <option key={user.id} value={user.email}>
                {user.full_name} · {ROLE_LABEL[user.role]}
              </option>
            ))}
          </datalist>
        </div>
        <button type="submit" className="btn btn-primary" disabled={!email.trim() || busy !== null}>
          {busy === "add" ? "Adding…" : "Add member"}
        </button>
        <button type="button" className="btn btn-secondary" onClick={() => setInvite(email.trim())}>
          <Icon name="plus" />
          Invite new user
        </button>
      </form>

      {added ? <p className="small" role="status">{added}</p> : null}
      {failure ? (
        <div className="field-error" role="alert">
          <Icon name="info" size={16} />
          <span>{memberErrorMessage(failure.error, failure.email)}</span>
          {failure.error.code === "USER_NOT_FOUND" ? (
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => setInvite(failure.email)}>
              Invite {failure.email}
            </button>
          ) : null}
        </div>
      ) : null}

      {members.error ? <ErrorNotice error={members.error} onRetry={members.reload} title="Could not load members" /> : null}
      {members.loading && !members.data ? <Loading label="Loading members…" /> : null}
      {members.data && members.data.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>User</th>
                <th>Role</th>
                <th>Added</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {members.data.map((member) => (
                <tr key={member.user_id}>
                  <td>
                    <div className="stack-xs">
                      <span className="strong">{member.full_name}</span>
                      <span className="muted small">{member.email}</span>
                    </div>
                  </td>
                  <td>{ROLE_LABEL[member.role]}</td>
                  <td className="muted">{formatDate(member.created_at)}</td>
                  <td className="members__actions">
                    {canRemoveMember(viewer, member) ? (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        aria-label={`Remove ${member.full_name || member.email}`}
                        disabled={busy !== null}
                        onClick={(event) => {
                          removalOpener.current = event.currentTarget;
                          confirmRemoval(member);
                        }}
                      >
                        Remove
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {members.data?.length === 0 ? <Notice>No members yet. Administrators can open every dataset without being added.</Notice> : null}

      <p className="muted small">
        {!isAdmin && (
          <>
            You can add Annotators and Dataset Administrators. You can remove Annotators.
            Only an Administrator can remove a Dataset Administrator from this dataset.{" "}
          </>
        )}
        Removing a member keeps their review decisions.
      </p>

      {removing ? (
        <Dialog
          title={`Remove ${removing.full_name || removing.email}?`}
          onClose={closeRemoval}
          returnFocus={() => (memberGone.current || !removalOpener.current?.isConnected ? emailField.current : removalOpener.current)}
          busy={busy !== null}
          actions={
            <>
              <button type="button" className="btn btn-ghost" disabled={busy !== null} onClick={closeRemoval}>
                Cancel
              </button>
              <button type="button" className="btn btn-danger" disabled={busy !== null} onClick={() => void remove(removing)}>
                {busy === "remove" ? "Removing…" : "Remove member"}
              </button>
            </>
          }
        >
          {removing.role === "administrator" ? (
            <p>
              {removing.email} is an Administrator. Only the membership is removed: Administrators open every dataset,
              so they keep access to this one.
            </p>
          ) : (
            <p>
              {removing.email} will no longer open this dataset or its searches. The review decisions they saved are
              kept.
            </p>
          )}
          {removeFailure ? (
            <div className="field-error" role="alert">
              <Icon name="info" size={16} />
              <span>{removeMemberErrorMessage(removeFailure, removing.full_name || removing.email)}</span>
            </div>
          ) : null}
        </Dialog>
      ) : null}

      {invite !== null ? (
        <InviteDialog
          initialEmail={invite}
          onClose={closeInvite}
          onInvited={users.reload}
          membershipStep="An invitation does not add the person to this dataset. Add their email here once they have created their account."
        />
      ) : null}
    </section>
  );
}
