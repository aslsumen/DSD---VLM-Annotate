/**
 * Administrator Email page (`#/email`): how this server sends invitations and
 * password-reset links, the outbox, and a test email.
 *
 * The settings are read-only. They come from the server environment
 * (INSTALLATION_MANUAL 5.3), so the SMTP password never reaches the database
 * or the browser, and a stolen session cannot point reset links elsewhere.
 */
import { useState, type FormEvent } from "react";

import { ErrorNotice, Frame, Icon, Loading, Notice, PageHeader } from "../components/ui";
import { api, toApiError, type ApiError } from "../lib/api";
import {
  clearedMessage,
  clearFailedLabel,
  emailBackendLabel,
  emailIssueStatus,
  emailKindLabel,
  smtpSecurityLabel,
  testEmailErrorMessage,
} from "../lib/email";
import { formatDateTime } from "../lib/format";
import { useApiData, useStatusPolling } from "../lib/hooks";
import { useSession } from "../lib/session";
import type { EmailService, EmailTestResult } from "../types";

function Settings({ service }: { service: EmailService }) {
  const { smtp } = service;
  return (
    <section className="stack" aria-labelledby="email-settings-heading">
      <div className="section-title">
        <div>
          <h3 id="email-settings-heading">Settings</h3>
          <p className="muted small">
            Set in the server environment and read-only here. The SMTP password is never shown. After a change,
            restart the API and the worker (Installation manual, section 5.3).
          </p>
        </div>
      </div>
      <Frame className="email-facts">
        <dl className="facts">
          <dt>Delivery</dt>
          <dd>{emailBackendLabel(service)}</dd>
          {smtp ? (
            <>
              <dt>Mail server</dt>
              <dd className="mono">
                {smtp.host}:{smtp.port}
              </dd>
              <dt>Encryption</dt>
              <dd>{smtpSecurityLabel(smtp.security)}</dd>
              <dt>Sign-in</dt>
              <dd>{smtp.username ? <span className="mono">{smtp.username}</span> : "None"}</dd>
              <dt>Timeout</dt>
              <dd>{smtp.timeout_seconds} s</dd>
            </>
          ) : null}
          {service.enabled ? (
            <>
              <dt>Sender</dt>
              <dd>{service.mail_from}</dd>
              <dt>Links open</dt>
              <dd className="mono">{service.public_url}</dd>
              <dt>Retries</dt>
              <dd>Up to {service.max_attempts} attempts, waiting 30 seconds and then twice as long each time, at most 1 hour</dd>
              <dt>Templates</dt>
              <dd>{service.templates_overridden ? "Customised (VLM_EMAIL_TEMPLATE_DIR)" : "Built-in"}</dd>
            </>
          ) : null}
        </dl>
      </Frame>
    </section>
  );
}

function Queue({ service, onChanged }: { service: EmailService; onChanged: () => void }) {
  const [clearing, setClearing] = useState(false);
  const [cleared, setCleared] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const { pending, sending, failed } = service.queue;

  async function clearFailed() {
    if (clearing) return;
    setClearing(true);
    setError(null);
    setCleared(null);
    try {
      const { removed } = await api.clearFailedEmails();
      setCleared(clearedMessage(removed));
    } catch (failure) {
      setError(toApiError(failure));
    } finally {
      setClearing(false);
      onChanged();
    }
  }

  return (
    <section className="stack" aria-labelledby="email-queue-heading">
      <div className="section-title">
        <div>
          <h3 id="email-queue-heading">Queue</h3>
          <p className="muted small">The worker sends queued emails. A delivered email is removed from the queue.</p>
        </div>
      </div>
      <div className="figures">
        <div>
          <span className="figure">{pending}</span>
          <span className="muted small">Waiting</span>
        </div>
        <div>
          <span className="figure">{sending}</span>
          <span className="muted small">Sending</span>
        </div>
        <div>
          <span className="figure">{failed}</span>
          <span className="muted small">Given up</span>
        </div>
      </div>
      {service.delivery_late && service.oldest_due_at ? (
        <Notice tone="warning" title="Emails are waiting">
          An email has been due since {formatDateTime(service.oldest_due_at)}. Check that the worker is running
          and can reach the mail server.
        </Notice>
      ) : null}
      {error ? <ErrorNotice error={error} title="Given-up emails were not cleared" /> : null}
      {cleared ? (
        <p className="small" role="status">
          {cleared}
        </p>
      ) : null}
      {service.issues.length > 0 ? (
        <>
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">Emails that failed at least once, latest first</caption>
              <thead>
                <tr>
                  <th>Last attempt</th>
                  <th>Email</th>
                  <th>Recipient</th>
                  <th>Status</th>
                  <th>Mail server answer</th>
                </tr>
              </thead>
              <tbody>
                {service.issues.map((issue) => (
                  <tr key={issue.id}>
                    <td className="muted">{formatDateTime(issue.updated_at)}</td>
                    <td>{emailKindLabel(issue.kind)}</td>
                    <td className="email-issue__recipient">{issue.recipient}</td>
                    <td>
                      <span className={issue.status === "failed" ? "chip chip--failed" : "chip chip--queued"}>
                        {emailIssueStatus(issue, formatDateTime)}
                      </span>
                    </td>
                    <td className="mono small email-issue__error">{issue.last_error}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row-between">
            <p className="muted small">
              A given-up email keeps no link. To try again, create a new invitation or reset link from the Users page.
            </p>
            {failed > 0 ? (
              <button type="button" className="btn btn-secondary btn-sm" disabled={clearing} onClick={() => void clearFailed()}>
                <Icon name="trash" />
                {clearing ? "Clearing…" : clearFailedLabel(failed)}
              </button>
            ) : null}
          </div>
        </>
      ) : (
        <p className="muted small">No email has failed.</p>
      )}
    </section>
  );
}

function TestEmail({ enabled }: { enabled: boolean }) {
  const session = useSession();
  const [to, setTo] = useState(session.user?.email ?? "");
  const [sending, setSending] = useState(false);
  const [result, setResult] = useState<EmailTestResult | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  async function send(event: FormEvent) {
    event.preventDefault();
    if (sending || !to.trim()) return;
    setSending(true);
    setResult(null);
    setError(null);
    try {
      setResult(await api.sendTestEmail(to.trim()));
    } catch (failure) {
      setError(toApiError(failure));
    } finally {
      setSending(false);
    }
  }

  return (
    <section className="stack" aria-labelledby="email-test-heading">
      <div className="section-title">
        <div>
          <h3 id="email-test-heading">Send a test email</h3>
          <p className="muted small">
            Sent at once through the settings above, without the queue, to check that the mail server accepts it.
          </p>
        </div>
      </div>
      <form className="row email-test" onSubmit={(event) => void send(event)}>
        <label htmlFor="email-test-to" className="sr-only">
          Send a test email to
        </label>
        <input
          id="email-test-to"
          type="email"
          className="input"
          value={to}
          maxLength={320}
          placeholder="you@example.com"
          disabled={!enabled || sending}
          onChange={(event) => setTo(event.target.value)}
        />
        <button type="submit" className="btn btn-primary" disabled={!enabled || sending || !to.trim()}>
          {sending ? "Sending…" : "Send test email"}
        </button>
      </form>
      {!enabled ? <p className="muted small">Available once email is set up.</p> : null}
      {result ? (
        <Notice tone="ok" title="Test email accepted">
          The mail server accepted the email for {result.to} ({result.sender}). If it does not arrive, check that
          inbox&apos;s spam folder, then the sender address and the mail server&apos;s own logs.
        </Notice>
      ) : null}
      {error ? (
        <Notice tone="danger" title="Test email not sent">
          {testEmailErrorMessage(error)}
        </Notice>
      ) : null}
    </section>
  );
}

export function EmailPage() {
  const service = useApiData(api.getEmailService, []);
  const data = service.data;
  // Follow the queue while emails are on their way.
  useStatusPolling(service, Boolean(data && data.queue.pending + data.queue.sending > 0), 5000);

  return (
    <div className="page">
      <PageHeader
        kicker="Administration"
        title="Email"
        subtitle="How this server sends invitations and password-reset links."
        actions={
          <button type="button" className="btn btn-secondary" disabled={service.loading} onClick={service.reload}>
            <Icon name="restart" />
            Refresh
          </button>
        }
      />
      {service.error ? <ErrorNotice error={service.error} onRetry={service.reload} /> : null}
      {service.loading && !data ? <Loading label="Loading email settings…" /> : null}
      {data ? (
        <div className="stack email-page">
          {!data.enabled ? (
            <Notice title="Email is off">
              Invitation and password-reset links are shown once in the app and shared by hand. To send them by
              email, set <code>VLM_EMAIL_BACKEND</code> and the mail server settings in the server environment, then
              restart the API and the worker (Installation manual, section 5.3).
            </Notice>
          ) : null}
          <Settings service={data} />
          {data.enabled || data.issues.length > 0 || data.queue.pending + data.queue.sending + data.queue.failed > 0 ? (
            <Queue service={data} onChanged={service.reload} />
          ) : null}
          <TestEmail enabled={data.enabled} />
        </div>
      ) : null}
    </div>
  );
}
