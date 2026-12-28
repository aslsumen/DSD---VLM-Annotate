/**
 * Search status (DET-3, NFR-9; Design Description v1.2, 4.4 and 5.3):
 * queued → running → done, or failed / partial, with one row per video job.
 */
import { Fragment, useEffect, useRef, useState } from "react";

import { JobStages } from "../components/JobStages";
import { ErrorNotice, Frame, Loading, Notice, PageHeader, ProgressBar, SearchChip } from "../components/ui";
import { api, toApiError, type ApiError } from "../lib/api";
import { formatDateTime, formatDuration, percent } from "../lib/format";
import { useApiData, useStatusPolling } from "../lib/hooks";
import { adapterDisplayName, MOCK_ADAPTER_DISCLOSURE, MOCK_ADAPTER_LABEL } from "../lib/mockLabel";
import { loadSearch } from "../lib/operations";
import { stageHeadline } from "../lib/stages";
import {
  countReview, hiddenCandidates, candidateCount, extendActionLabel, isActive, jobRowDetail,
  newVideosMessage, partialLoadMessage, retryActionLabel, summarizeSearch,
} from "../lib/search";
import { useSession } from "../lib/session";
import type { Job } from "../types";

const JOB_LABEL: Record<Job["status"], string> = {
  queued: "Queued",
  running: "Running",
  succeeded: "Done",
  failed: "Failed",
  canceled: "Canceled",
};

export function SearchPage({ datasetId, searchId }: { datasetId: number; searchId: number }) {
  const session = useSession();
  // Each load is numbered when it starts, so an action can wait for data read after it.
  const loadsStarted = useRef(0);
  const data = useApiData(async (signal) => {
    const generation = ++loadsStarted.current;
    return { ...(await loadSearch(datasetId, searchId, signal)), generation };
  }, [datasetId, searchId]);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [changing, setChanging] = useState(false);
  const [lastAction, setLastAction] = useState<"cancel" | "retry" | "extend" | null>(null);
  // After an action, its buttons stay disabled until a load started after the response
  // arrives (or fails): the page still shows the counts read before it, such as new videos.
  const [awaitedLoad, setAwaitedLoad] = useState<number | null>(null);
  const refreshPending = awaitedLoad !== null && !data.error && (data.data?.generation ?? 0) < awaitedLoad;
  const busy = changing || refreshPending;
  // Names the action in progress on its button until the refreshed data arrives.
  const pendingAction = busy ? lastAction : null;
  // Which video rows show their stage list; kept by search-video id so polling does not collapse them.
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(new Set());
  const toggleStages = (id: number) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const active = data.data ? isActive(data.data.search.status) : false;
  const reload = data.reload;
  useStatusPolling(data, active, 2500);
  // Finished searches stop polling. Check for uploads when returning to the tab.
  useEffect(() => {
    if (active || busy || data.loading || !data.data) return;
    const onVisible = () => {
      if (document.visibilityState === "visible") reload();
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, [active, busy, data.loading, data.data, reload]);

  async function changeSearch(kind: "retry" | "cancel" | "extend") {
    if (busy) return;
    setChanging(true);
    setLastAction(kind);
    setActionError(null);
    try {
      await api.changeSearch(datasetId, searchId, kind);
    } catch (failure) {
      const error = toApiError(failure);
      // Another tab or a double click already queued the new videos: the reload shows them.
      if (!(kind === "extend" && error.code === "SEARCH_UP_TO_DATE")) setActionError(error);
    } finally {
      setAwaitedLoad(loadsStarted.current + 1);
      setChanging(false);
      reload();
    }
  }

  if (data.loading && !data.data) {
    return (
      <div className="page">
        <Loading label="Loading search…" />
      </div>
    );
  }
  if (!data.data) {
    return (
      <div className="page">
        <PageHeader title="Search" back={{ href: `#/workspace/datasets/${datasetId}`, label: "Dataset" }} />
        {data.error ? (
          <ErrorNotice error={data.error} onRetry={reload} />
        ) : (
          <Notice tone="warning">This search does not exist anymore.</Notice>
        )}
      </div>
    );
  }

  const { dataset, search, videos, jobs, candidates, partialError, changed } = data.data;
  const videoName = new Map(videos.map((video) => [video.id, video.original_filename]));
  const counts = countReview(candidates);
  // When the list changed while it loaded, the server's total is stale: only the loaded count is known.
  const hidden = changed ? 0 : hiddenCandidates(search, candidates);
  const total = counts.all + hidden;
  const videoCount = changed ? new Set(candidates.map(candidate => candidate.video_id)).size : search.done_videos;
  const summary = summarizeSearch(jobs);
  const jobsById = new Map(jobs.map(job => [job.id, job]));
  const rows = search.videos.map(row => {
    const job = row.job_id === null ? undefined : jobsById.get(row.job_id);
    // A canceled job is mirrored as a failed SearchVideo with this explicit reason.
    const outcome = job?.status ?? (row.status !== "failed" ? row.status :
      row.error_message === "Job canceled" ? "canceled" : "incomplete");
    return { row, job, outcome } as const;
  });
  const canceled = rows.filter(({ outcome }) => outcome === "canceled").length;
  const failed = rows.filter(({ outcome }) => outcome === "failed").length;
  const unknown = rows.filter(({ outcome }) => outcome === "incomplete").length;
  const failureMessage = jobs.find(job => job.status === "failed" && job.error_message)?.error_message;
  const outcomeText = [
    canceled && `${canceled} canceled`, failed && `${failed} failed`, unknown && `${unknown} did not complete`,
  ].filter(Boolean).join(" · ");
  const status = search.status !== "failed" ? search.status :
    canceled > 0 && canceled === rows.length ? "canceled" : failed > 0 && failed === rows.length ? "failed" : "incomplete";
  const finished = status === "done" || status === "partial";
  const terminal = !active;
  const retryable = search.videos.some(row => row.status === "failed" &&
    (row.job_id === null || ["failed", "canceled"].includes(jobsById.get(row.job_id)?.status ?? "")));
  const retryLabel = retryActionLabel(canceled, failed);
  const newVideos = search.new_videos ?? 0;
  const extendable = session.canManage && newVideos > 0;

  const steps = [
    { label: "Queued", sub: `${search.total_videos} ${search.total_videos === 1 ? "video" : "videos"}`, state: "done" },
    {
      label: "Running",
      sub: status === "queued" ? "waiting" : `${search.done_videos} of ${search.total_videos} processed`,
      state: status === "queued" ? "todo" : status === "running" ? "current" : "done",
    },
    {
      label: status === "partial" ? "Partial results ready" : status === "canceled" ? "Canceled" :
        status === "incomplete" ? "Did not complete" : status === "failed" ? "Failed" : "Done",
      sub: terminal ? candidateCount(total, changed) : "—",
      state: finished ? "done" : status === "failed" ? "failed" : terminal ? "stopped" : "todo",
    },
  ];

  return (
    <div className="page page--medium">
      <PageHeader
        back={{ href: `#/workspace/datasets/${datasetId}`, label: dataset.name }}
        kicker="Search"
        title={search.title || search.prompt}
        subtitle={<span className="prompt-quote">“{search.prompt}”</span>}
        actions={
          session.canManage && (active || retryable || extendable) ? (
            <div className="row">
              {active && (
                <button className="btn btn-secondary" disabled={busy} onClick={() => void changeSearch("cancel")}>
                  {pendingAction === "cancel" ? "Canceling…" : "Cancel search"}
                </button>
              )}
              {retryable && (
                <button className="btn btn-secondary" disabled={busy} onClick={() => void changeSearch("retry")}>
                  {pendingAction === "retry" ? "Retrying…" : retryLabel}
                </button>
              )}
              {extendable && (
                <button className="btn btn-primary" disabled={busy} onClick={() => void changeSearch("extend")}>
                  {extendActionLabel(newVideos)}
                </button>
              )}
            </div>
          ) : null
        }
      />

      <div className="steps">
        {steps.map((step, index) => (
          <div key={step.label + index} className={`step step--${step.state}`}>
            <span className="step__mark">{step.state === "done" ? "✓" : step.state === "failed" ? "!" : step.state === "stopped" ? "–" : index + 1}</span>
            <span className="step__text">
              <span className="strong">{step.label}</span>
              <span className="muted small">{step.sub}</span>
            </span>
          </div>
        ))}
      </div>

      {data.error ? <ErrorNotice error={data.error} onRetry={reload} title="Refresh failed" /> : null}
      {actionError ? <ErrorNotice error={actionError} title="The action failed" /> : null}
      {newVideos > 0 ? (
        <Notice tone="info" title={newVideos === 1 ? "New video in the dataset" : "New videos in the dataset"}>
          {newVideosMessage(newVideos, session.canManage)}
        </Notice>
      ) : null}

      {(hidden > 0 || partialError) && (
        <Notice tone={partialError ? "warning" : undefined}>
          {hidden > 0 ? `${candidates.length} of ${total} candidates are loaded.` : `${candidates.length} candidates are loaded.`}{" "}
          The review status counts cover the loaded ones.{" "}
          {partialError ? `${partialLoadMessage(partialError)} ` : "The search found more after this page was loaded. "}
          <button type="button" className="btn btn-secondary btn-sm" disabled={data.loading} onClick={data.reload}>
            {partialError ? "Retry" : "Refresh"}
          </button>
        </Notice>
      )}
      <Frame className="status-frame">
        <div className="status-frame__chip">
          <SearchChip status={status} progress={summary.progress} />
          {summary.adapters.length ? (
            <span className="muted small">
              Model: {summary.adapters.map(adapterDisplayName).join(", ")}
            </span>
          ) : null}
          {terminal && (search.elapsed_seconds ?? 0) > 0 ? (
            <span className="muted small tabular">
              · {formatDuration(search.elapsed_seconds)} elapsed across current jobs (includes idle time)
            </span>
          ) : null}
        </div>
        {summary.adapters.includes("mock") ? (
          <p className="muted small" role="note">
            <strong>{MOCK_ADAPTER_LABEL}:</strong> {MOCK_ADAPTER_DISCLOSURE}
          </p>
        ) : null}
        {status === "queued" ? (
          <>
            <h3>Waiting in the queue</h3>
            <p className="muted">
              The search will start automatically as soon as processing capacity is available. You can leave
              this page and return anytime.
            </p>
          </>
        ) : null}
        {status === "running" ? (
          <>
            <div className="row-between">
              <h3>Searching the videos</h3>
              <span className="big-figure">{percent(summary.progress)}</span>
            </div>
            <ProgressBar value={summary.progress} label="Search progress" thick />
            <div className="muted small tabular">
              {search.done_videos} of {search.total_videos} videos processed · {formatDuration(search.elapsed_seconds ?? 0)} elapsed across current jobs (includes idle time)
            </div>
            <p className="muted small">
              You can leave this page. Processing continues in the background.
            </p>
          </>
        ) : null}
        {counts.all > 0 ? (
          <>
            <h3>
              {candidateCount(total, changed)} {changed ? "from" : "in"} {videoCount}{" "}
              {videoCount === 1 ? "video" : "videos"}
            </h3>
            <p className="muted">
              {counts.unreviewed} unreviewed · {counts.accepted} accepted · {counts.rejected} rejected
            </p>
            {active ? (
              <Notice tone="info" title="Partial results ready while the search runs">
                Candidates from completed videos are already reviewable. Remaining videos keep
                processing and the list refreshes automatically; accept or reject what is ready now.
              </Notice>
            ) : null}
            {status === "partial" ? (
              <Notice tone="warning" title="Partial results">
                {outcomeText && `${outcomeText}. `}Results from completed videos are ready.
              </Notice>
            ) : null}
            <div className="row">
              <a className="btn btn-primary btn-lg" href={`#/workspace/datasets/${datasetId}/searches/${searchId}/review`}>
                {active ? "Review ready candidates" : "Review candidates"}
              </a>
            </div>
          </>
        ) : null}
        {finished && search.total_videos === 0 && (
          <Notice title="No videos were queued">
            This search found no ready videos at launch.{" "}
            {newVideos > 0 ? "The dataset has ready videos now: run the search on them." : "Upload videos to the dataset, then run the search on them."}
          </Notice>
        )}
        {finished && search.total_videos > 0 && counts.all === 0 ? (
          <>
            <h3>No candidates found</h3>
            <p className="muted">
              The processed videos returned no candidates. {outcomeText}
            </p>
            {session.canManage ? (
              <a className="btn btn-secondary align-start" href={`#/workspace/datasets/${datasetId}/searches/new`}>
                New search
              </a>
            ) : null}
          </>
        ) : null}
        {(status === "failed" || status === "canceled" || status === "incomplete") && (
          <Notice tone={status === "failed" ? "danger" : "warning"} title={
            status === "failed" ? "The search failed" : status === "canceled" ? "Search canceled" : "Search did not complete"
          }>
            {outcomeText || "See individual video statuses below."}
            {failureMessage && ` · ${failureMessage}`}
          </Notice>
        )}
      </Frame>

      <section className="stack">
        <h3>Videos in this search</h3>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Video</th>
                <th>Status</th>
                <th>Progress</th>
                <th>Model</th>
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ row, job, outcome }) => {
                const label = outcome === "done" ? "Done" : outcome === "incomplete" ? "Did not complete" : JOB_LABEL[outcome];
                const open = expanded.has(row.id);
                const detailId = `stages-${row.id}`;
                const headline = job ? stageHeadline(job) : null;
                const detail = jobRowDetail(outcome, job, row);
                return (
                  <Fragment key={row.id}>
                    <tr>
                      <td className="truncate">{videoName.get(row.video_id) ?? `Video ${row.video_id}`}</td>
                      <td>
                        <span
                          className={`chip chip--job-${outcome}`}
                          title={
                            job
                              ? job.error_code && job.error_message
                                ? `[${job.error_code}] ${job.error_message}`
                                : job.error_message ?? undefined
                              : row.error_message ?? undefined
                          }
                        >
                          {label}
                        </span>
                        {detail ? (
                          <div
                            className="muted small"
                            role={detail.tone === "warning" ? "note" : undefined}
                            title={detail.title}
                          >
                            {detail.text}
                          </div>
                        ) : null}
                      </td>
                      <td className="tabular">
                        {job ? percent(job.status === "succeeded" ? 1 : job.progress) : "—"}
                        {job && job.attempts > 1 && <span className="muted small"> · attempt {job.attempts}</span>}
                        {headline && <div className="muted small">{headline}</div>}
                        {job ? (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm stage-toggle"
                            aria-expanded={open}
                            aria-controls={detailId}
                            onClick={() => toggleStages(row.id)}
                          >
                            {open ? "Hide stages" : "Stages"}
                          </button>
                        ) : null}
                      </td>
                      <td className="small">{job?.adapter_name ? adapterDisplayName(job.adapter_name) : "—"}</td>
                      <td className="muted small">{job ? formatDateTime(job.finished_at ?? job.started_at ?? job.created_at) : "—"}</td>
                    </tr>
                    {job && open ? (
                      <tr className="stage-detail-row">
                        <td className="stage-detail-cell" colSpan={5}>
                          <JobStages job={job} id={detailId} />
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

    </div>
  );
}
