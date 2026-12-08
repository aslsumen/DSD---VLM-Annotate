/**
 * Dataset members (USR-3, USR-4): list, add an existing account, or invite a new
 * one. Shown to Administrators and Dataset Administrators. The API has no route
 * to remove a membership yet.
 */
import { useCallback, useState, type FormEvent } from "react";

import { api, toApiError, type ApiError } from "../lib/api";
import { formatDate } from "../lib/format";
import { useApiData } from "../lib/hooks";
import { assignableUsers, memberErrorMessage } from "../lib/members";
import { ROLE_LABEL } from "../lib/search";
import { useSession } from "../lib/session";
import { InviteDialog } from "./InviteDialog";
import { ErrorNotice, Icon, Loading, Notice } from "./ui";

export function MembersPanel({ datasetId }: { datasetId: number }) {
  const session = useSession();
  const isAdmin = session.role === "administrator";
  const members = useApiData((signal) => api.listMembers(datasetId, signal), [datasetId]);
  // Only Administrators may list accounts; Dataset Administrators type the address.
  const users = useApiData((signal) => (isAdmin ? api.listUsers(signal) : Promise.resolve([])), [isAdmin]);
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<{ email: string; error: ApiError } | null>(null);
  const [added, setAdded] = useState("");
  const [invite, setInvite] = useState<string | null>(null);
  const closeInvite = useCallback(() => setInvite(null), []);

  const suggestions = assignableUsers(users.data ?? [], members.data ?? []);

  async function add(event: FormEvent) {
    event.preventDefault();
    const target = email.trim();
    if (!target || busy) return;
    setBusy(true);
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
      setBusy(false);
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
        <button type="submit" className="btn btn-primary" disabled={!email.trim() || busy}>
          {busy ? "Adding…" : "Add member"}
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
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {members.data?.length === 0 ? <Notice>No members yet. Administrators can open every dataset without being added.</Notice> : null}

      <p className="muted small">
        {isAdmin ? "" : "You can add Annotators. "}Removing a member is not available yet.
      </p>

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
