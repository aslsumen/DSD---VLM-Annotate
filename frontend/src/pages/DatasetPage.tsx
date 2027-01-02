/**
 * Dataset page (DS-1, DS-2, DS-4, PR-1, DET-3, REV-4, NFR-9;
 * Design Description v1.2, 5.3): videos with upload, and one row per search.
 */
import type { DragEvent } from "react";
import { useRef, useState } from "react";

import { MembersPanel } from "../components/MembersPanel";
import {
  Dialog,
  EmptyState,
  ErrorNotice,
  Icon,
  Loading,
  Notice,
  PageHeader,
  ProgressBar,
  SearchChip,
  Toast,
} from "../components/ui";
import { api, toApiError, type ApiError } from "../lib/api";
import { confirmsDatasetName, datasetDeleteErrorMessage, datasetDeletionSummary } from "../lib/datasets";
import { formatBytes, formatClock, formatDate, formatResolution, percent } from "../lib/format";
import { useApiData, useStatusPolling } from "../lib/hooks";
import { navigate, parseRoute } from "../lib/router";
import { loadHistory } from "../lib/operations";
import { historySearchStatus, isActive } from "../lib/search";
import { useSession } from "../lib/session";
import { VERIFIER_NOTE_SHORT, VERIFIER_NOTE_TITLE } from "../lib/verifier";
import type { Video } from "../types";

async function loadDataset(id: number, signal: AbortSignal) {
  const [dataset, videos, searches] = await Promise.all([
    api.getDataset(id, signal), api.listVideos(id, signal), loadHistory(id, signal),
  ]);
  return { dataset, videos, searches };
}

const ALLOWED_VIDEO_EXTENSIONS = [".mp4", ".mov", ".m4v", ".webm", ".mkv"];
const ALLOWED_VIDEO_ACCEPT = ".mp4,.mov,.m4v,.webm,.mkv,video/mp4,video/quicktime,video/x-m4v,video/webm,video/x-matroska,video/matroska";

interface UploadState {
  name: string;
  index: number;
  total: number;
  fraction: number;
}

function SearchRow({ search, total, reviewed }: Awaited<ReturnType<typeof loadHistory>>[number]) {
  const failedOnly = Math.max(0, search.failed_videos - (search.canceled_videos ?? 0));
  const canceled = search.canceled_videos ?? 0;
  return (
    <div className="search-row">
      <a className="search-row__main" href={`#/workspace/datasets/${search.dataset_id}/searches/${search.id}`}>
        <span className="search-row__title">{search.title || search.prompt}</span>
        <span className="search-row__prompt">“{search.prompt}”</span>
      </a>
      <div className="search-row__status"><SearchChip status={historySearchStatus(search)} progress={search.progress} /></div>
      <div className="search-row__meta tabular">
        {total > 0 && <span>{reviewed} / {total} reviewed</span>}
        <span>{search.done_videos} of {search.total_videos} videos processed</span>
        {failedOnly > 0 && <span>{failedOnly} failed</span>}
        {canceled > 0 && <span>{canceled} canceled</span>}
      </div>
    </div>
  );
}

export function DatasetPage({ datasetId }: { datasetId: number }) {
  const session = useSession();
  const data = useApiData((signal) => loadDataset(datasetId, signal), [datasetId]);
  const fileInput = useRef<HTMLInputElement>(null);
  const videosHeading = useRef<HTMLHeadingElement>(null);
  // The deleted video's row goes with its Delete button, so focus then goes to the Videos heading.
  const videoGone = useRef(false);
  const [dragging, setDragging] = useState(false);
  const [upload, setUpload] = useState<UploadState | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [deletingVideo, setDeletingVideo] = useState<Video | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [toast, setToast] = useState("");
  const [confirmation, setConfirmation] = useState<{
    tag: string; videos: number; searches: number;
  } | null>(null);
  const [datasetBusy, setDatasetBusy] = useState(false);
  const [datasetError, setDatasetError] = useState<string | null>(null);
  const [confirmName, setConfirmName] = useState("");

  const anyActive = data.data?.searches.some(({ search }) => isActive(search.status)) ?? false;

  const reload = data.reload;
  useStatusPolling(data, anyActive, 3000);

  async function uploadFiles(files: File[]) {
    if (!data.data || files.length === 0) return;
    setActionError(null);
    const unsupported = files.filter((file) => {
      const lower = file.name.toLowerCase();
      return !ALLOWED_VIDEO_EXTENSIONS.some((ext) => lower.endsWith(ext));
    });
    if (unsupported.length > 0) {
      setActionError(
        toApiError(
          new Error(
            `Supported formats: MP4, MOV, M4V, WebM, MKV. Unsupported: ${unsupported.map((f) => f.name).join(", ")}`,
          ),
        ),
      );
      return;
    }
    const uploaded: Video[] = [];
    try {
      for (const [index, file] of files.entries()) {
        setUpload({ name: file.name, index: index + 1, total: files.length, fraction: 0 });
        const video = await api.uploadVideo(datasetId, file, (fraction) =>
          setUpload({ name: file.name, index: index + 1, total: files.length, fraction }),
        );
        uploaded.push(video);
      }
    } catch (failure) {
      setActionError(toApiError(failure));
    } finally {
      setUpload(null);
      data.reload();
    }
    if (uploaded.length === 0) return;
    setToast(`${uploaded.length} ${uploaded.length === 1 ? "video" : "videos"} uploaded.`);
  }

  async function removeVideo(video: Video) {
    setDeleteBusy(true);
    setActionError(null);
    try {
      await api.deleteVideo(video.id);
      videoGone.current = true;
      setToast(`${video.original_filename} deleted.`);
    } catch (failure) {
      setActionError(toApiError(failure));
    } finally {
      setDeleteBusy(false);
      setDeletingVideo(null);
      reload();
    }
  }

  function openDatasetDelete() {
    setDatasetError(null);
    setConfirmName("");
    setActionError(null);
    setConfirmation({ tag: dataset.deletion_etag, videos: videos.length, searches: searches.length });
  }

  async function removeDataset() {
    if (datasetBusy || !confirmation || confirmation.tag !== dataset.deletion_etag ||
        !confirmsDatasetName(dataset.name, confirmName)) return;
    setDatasetBusy(true);
    setDatasetError(null);
    try {
      await api.deleteDataset(datasetId, confirmation.tag, confirmation.videos, confirmation.searches);
      // The person may have moved on while the request ran: only leave the deleted dataset's own view.
      const route = parseRoute(window.location.hash);
      if (route.name === "dataset" && route.datasetId === datasetId) navigate("/");
    } catch (failure) {
      const error = toApiError(failure);
      if (error.status === 412 || error.status === 404) {
        setConfirmation(null);
        setActionError(error);
      } else {
        setDatasetError(datasetDeleteErrorMessage(error));
      }
      setDatasetBusy(false);
      reload();
    }
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (upload) return;
    void uploadFiles([...event.dataTransfer.files]);
  }

  if (data.loading && !data.data) {
    return (
      <div className="page">
        <Loading label="Loading dataset…" />
      </div>
    );
  }
  if (!data.data) {
    return (
      <div className="page">
        <PageHeader title="Dataset" back={{ href: "#/", label: "Datasets" }} />
        {data.error ? <ErrorNotice error={data.error} onRetry={data.reload} /> : null}
      </div>
    );
  }

  const { dataset, videos, searches } = data.data;
  const readyVideos = videos.filter((video) => video.status === "ready");
  const meta = `${videos.length} ${videos.length === 1 ? "video" : "videos"} · ${searches.length} ${
    searches.length === 1 ? "search" : "searches"
  } · created ${formatDate(dataset.created_at)}`;
  return (
    <div className="page page--wide">
      <PageHeader
        back={{ href: "#/", label: "Datasets" }}
        title={dataset.name}
        subtitle={meta}
        actions={
          session.canManage ? (
            <>
              <button
                type="button"
                className="btn btn-primary"
                disabled={readyVideos.length === 0 || upload !== null}
                title={
                  readyVideos.length === 0
                    ? "Upload at least one video first"
                    : upload !== null
                      ? "Wait for the upload to finish"
                      : undefined
                }
                onClick={() => navigate(`/workspace/datasets/${datasetId}/searches/new`)}
              >
                <Icon name="search" />
                New search
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={upload !== null || anyActive}
                title={
                  anyActive
                    ? "Cancel the running search or wait for it to finish first"
                    : upload !== null
                      ? "Wait for the upload to finish"
                      : "Delete this dataset with its videos, searches, decisions and exports"
                }
                onClick={openDatasetDelete}
              >
                Delete dataset
              </button>
            </>
          ) : null
        }
      />

      {data.error ? <ErrorNotice error={data.error} onRetry={data.reload} title="Refresh failed" /> : null}
      {actionError ? <ErrorNotice error={actionError} title="The action failed" /> : null}
      {session.role === "administrator" ? (
        <div className="verifier-note verifier-note--inline" role="note" aria-label="How review decisions are exported">
          <Icon name="info" size={15} />
          <div>
            <strong>{VERIFIER_NOTE_TITLE}</strong>
            <p>{VERIFIER_NOTE_SHORT}</p>
          </div>
        </div>
      ) : null}

      <div className="two-col">
        <section className="stack" aria-labelledby="videos-heading">
          <div className="section-title">
            <h3 id="videos-heading" ref={videosHeading} tabIndex={-1}>Videos</h3>
            <span className="muted tabular">{videos.length}</span>
          </div>

          {session.canManage ? (
            <div
              className={dragging ? "dropzone dropzone--active" : "dropzone"}
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
            >
              <Icon name="upload" size={22} className="accent" />
              <div className="dropzone__text">
                <div className="strong">Drop video files here</div>
                <div className="muted small">MP4, MOV, M4V, WebM, or MKV videos.</div>
              </div>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={upload !== null}
                onClick={() => fileInput.current?.click()}
              >
                Choose files
              </button>
              <input
                ref={fileInput}
                type="file"
                accept={ALLOWED_VIDEO_ACCEPT}
                multiple
                hidden
                onChange={(event) => {
                  const files = [...(event.target.files ?? [])];
                  const input = event.currentTarget;
                  void uploadFiles(files).finally(() => { input.value = ""; });
                }}
              />
            </div>
          ) : null}

          {upload ? (
            <div className="upload-progress">
              <div className="row-between small">
                <span className="row">
                  <Icon name="spinner" spin size={14} className="accent" />
                  Uploading {upload.name}
                  {upload.total > 1 ? ` (${upload.index} of ${upload.total})` : ""}
                </span>
                <span className="muted tabular">{percent(upload.fraction)}</span>
              </div>
              <ProgressBar value={upload.fraction} label={`Upload of ${upload.name}`} />
            </div>
          ) : null}

          {videos.length > 0 ? (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Duration</th>
                    <th>Resolution</th>
                    <th>Size</th>
                    <th>Uploaded</th>
                    {session.canManage ? <th className="right">Actions</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {videos.map((video) => (
                    <tr key={video.id}>
                      <td>
                        <span className="row">
                          <Icon name="film" size={15} className="muted" />
                          <span className="truncate" title={video.original_filename}>
                            {video.original_filename}
                          </span>
                          {video.status !== "ready" ? (
                            <span
                              className={video.status === "failed" ? "chip chip--failed" : "chip chip--running"}
                              title={video.error_message ?? undefined}
                            >
                              {video.status === "failed" ? "Failed" : "Processing"}
                            </span>
                          ) : null}
                        </span>
                      </td>
                      <td className="tabular">{formatClock(video.duration_seconds)}</td>
                      <td className="tabular">{formatResolution(video.width, video.height)}</td>
                      <td className="tabular">{formatBytes(video.size_bytes)}</td>
                      <td className="muted">{formatDate(video.created_at)}</td>
                      {session.canManage ? (
                        <td className="right">
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm btn-icon"
                            onClick={() => {
                              videoGone.current = false;
                              setDeletingVideo(video);
                            }}
                            aria-label={`Delete ${video.original_filename}`}
                            title="Delete video"
                          >
                            <Icon name="trash" size={14} />
                          </button>
                        </td>
                      ) : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState title="No videos yet">
              {session.canManage
                ? "Upload videos to start searching this dataset."
                : "An administrator has not uploaded videos yet."}
            </EmptyState>
          )}
        </section>

        <section className="stack" aria-labelledby="searches-heading">
          <div className="section-title">
            <h3 id="searches-heading">Searches</h3>
            <span className="muted tabular">{searches.length}</span>
          </div>
          {searches.length > 0 ? (
            <div className="search-list">
              {searches.map(item => <SearchRow key={item.search.id} {...item} />)}
            </div>
          ) : (
            <EmptyState title="No searches yet">
              {session.canManage
                ? readyVideos.length
                  ? "Describe an action in plain language and run it on every video of this dataset."
                  : "Upload a video, then run a search."
                : "Searches started by an Administrator or Dataset Administrator will appear here."}
            </EmptyState>
          )}
          {!session.canManage ? (
            <Notice>Open a finished search to review its candidates.</Notice>
          ) : null}
        </section>
      </div>

      {session.canManage ? <MembersPanel datasetId={datasetId} /> : null}

      {deletingVideo ? (
        <Dialog
          title={`Delete ${deletingVideo.original_filename}?`}
          onClose={() => setDeletingVideo(null)}
          returnFocus={() => (videoGone.current ? videosHeading.current : null)}
          busy={deleteBusy}
          actions={
            <>
              <button type="button" className="btn btn-ghost" disabled={deleteBusy} onClick={() => setDeletingVideo(null)}>
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={deleteBusy}
                onClick={() => void removeVideo(deletingVideo)}
              >
                {deleteBusy ? "Deleting…" : "Delete video"}
              </button>
            </>
          }
        >
          <p>
            The video file is removed from the dataset, with its processing jobs, candidates and preview clips.
          </p>
          <Notice tone="warning">All review decisions for this video will be permanently deleted.</Notice>
        </Dialog>
      ) : null}

      {confirmation && confirmation.tag === dataset.deletion_etag ? (
        <Dialog
          title={`Delete ${dataset.name}?`}
          onClose={() => setConfirmation(null)}
          busy={datasetBusy}
          actions={
            <>
              <button type="button" className="btn btn-ghost" disabled={datasetBusy} onClick={() => setConfirmation(null)}>
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={datasetBusy || !confirmsDatasetName(dataset.name, confirmName)}
                onClick={() => void removeDataset()}
              >
                {datasetBusy ? "Deleting…" : "Delete dataset"}
              </button>
            </>
          }
        >
          <form
            className="stack"
            onSubmit={(event) => {
              event.preventDefault();
              if (confirmsDatasetName(dataset.name, confirmName)) void removeDataset();
            }}
          >
            <Notice tone="warning">{datasetDeletionSummary(confirmation.videos, confirmation.searches)}</Notice>
            <div className="field">
              <label htmlFor="confirm-dataset-name">
                Type <strong>{dataset.name}</strong> to confirm
              </label>
              <input
                id="confirm-dataset-name"
                className="input"
                value={confirmName}
                autoComplete="off"
                disabled={datasetBusy}
                onChange={(event) => setConfirmName(event.target.value)}
              />
            </div>
            {datasetError ? (
              <div className="field-error" role="alert">
                {datasetError}
              </div>
            ) : null}
          </form>
        </Dialog>
      ) : null}

      {toast ? <Toast message={toast} onDone={() => setToast("")} /> : null}
    </div>
  );
}
