/**
 * Users (USR-2, USR-4, USR-5; Design Description v1.2, 5.5).
 *
 * Wired to the Sprint 3 auth API: the user list (Administrators only) and
 * invitations. No mail transport exists yet, so the invitation link is shown once
 * for the inviter to send. Dataset membership is managed on each dataset page.
 * Not yet available in the backend: role changes and deactivation (USR-7).
 */
import { useCallback, useState } from "react";

import { InviteDialog } from "../components/InviteDialog";
import { ErrorNotice, Icon, Loading, Notice, PageHeader } from "../components/ui";
import { api } from "../lib/api";
import { formatDate } from "../lib/format";
import { useApiData } from "../lib/hooks";
import { ROLE_LABEL } from "../lib/search";
import { useSession } from "../lib/session";

export function UsersPage() {
  const session = useSession();
  const isAdmin = session.role === "administrator";
  const users = useApiData(
    (signal) => (isAdmin ? api.listUsers(signal) : Promise.resolve(null)),
    [isAdmin],
  );
  const [inviting, setInviting] = useState(false);
  const closeInvite = useCallback(() => setInviting(false), []);

  return (
    <div className="page page--wide">
      <PageHeader
        kicker="Administration"
        title="Users"
        subtitle={
          isAdmin
            ? users.data
              ? `${users.data.length} ${users.data.length === 1 ? "account" : "accounts"}`
              : "Loading accounts…"
            : "Invite Annotators to work on your datasets."
        }
        actions={
          <button type="button" className="btn btn-primary" onClick={() => setInviting(true)}>
            <Icon name="plus" />
            Invite user
          </button>
        }
      />

      {isAdmin ? (
        <>
          {users.error ? <ErrorNotice error={users.error} onRetry={users.reload} /> : null}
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
                    </tr>
                  </thead>
                  <tbody>
                    {users.data.map((user) => (
                      <tr key={user.id}>
                        <td>
                          <div className="stack-xs">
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
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Notice>
                No accounts yet. Create the first administrator with the bootstrap command (see the installation
                manual), then invite people here.
              </Notice>
            )
          ) : null}
        </>
      ) : (
        <Notice>The list of users is visible to Administrators only.</Notice>
      )}

      <p className="muted small">
        Open a dataset to add members. Invited users can be added after they create their account.
        Role changes and account deactivation are unavailable.
      </p>

      {inviting ? <InviteDialog onClose={closeInvite} onInvited={() => users.reload()} /> : null}
    </div>
  );
}
