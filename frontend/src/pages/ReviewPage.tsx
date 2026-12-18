/**
 * Review screen (REV-1 to REV-5, DET-2, DET-4, NFR-7; Design Description v1.2, 5.4).
 *
 * - One list with the candidates of every video of the search, filtered by status
 *   only (no video filter, NFR-7), sortable by confidence or by time.
 * - The full video plays from the selected candidate; the reviewer can move before
 *   and after it (REV-1). A clip view is kept for quick checks.
 * - Start/end are adjusted on a zoomed track or with ±0.5 s steppers (REV-2); the
 *   model times stay stored for the timestamp-precision KPI (NFR-5).
 * - Accept / reject is reversible (REV-3): a reviewer can change the verdict or clear
 *   the decision and return the candidate to "unreviewed" at any time.
 * - Saved decisions belong to individual reviewers per candidate.
 */
import type { MouseEvent as ReactMouseEvent, PointerEvent as ReactPointerEvent } from "react";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";

import { CandidateThumbnail } from "../components/CandidateThumbnail";
import {
  AriaLive,
  Dialog,
  EmptyState,
  ErrorNotice,
  Icon,
  Loading,
  Notice,
  ReviewChip,
} from "../components/ui";
import { loadSearch } from "../lib/operations";
import {
  api, ApiError, candidateClipUrl, ensureMediaSession, getStoredToken, probeMedia, toApiError,
  videoStreamUrl, withAnnotation,
} from "../lib/api";
import { formatClock, formatScore, formatTimestamp, percent } from "../lib/format";
import { useApiData, useStoredBoolean, useStoredString } from "../lib/hooks";
import {
  countReview,
  finalBounds,
  hiddenCandidates,
  partialLoadMessage,
  reviewStatus,
  summarizeSearch,
  canReview,
  withSavedReviews,
  type ReviewStatus,
  type SavedReview,
} from "../lib/search";
import { moveReviewBound, reviewInterval, reviewSeconds } from "../lib/reviewBounds";
import { useSession } from "../lib/session";
import type { ReviewDraft } from "../lib/reviewDrafts";
import { createThumbnailStore } from "../lib/thumbnails";
import type { Candidate, Video } from "../types";

type Filter = "all" | ReviewStatus;
type Sort = "confidence" | "time";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "unreviewed", label: "Unreviewed" },
  { value: "accepted", label: "Accepted" },
  { value: "rejected", label: "Rejected" },
];

const SHORTCUTS = [
  ["A", "Accept"],
  ["R", "Reject"],
  ["N", "Next unreviewed"],
  ["↓ / ↑", "Next / previous candidate"],
  ["Space", "Play / pause"],
  ["?", "Show shortcuts"],
] as const;

const STEP = 0.5;

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target.tagName === "INPUT" ||
    target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT"
  );
}

export function ReviewPage({ datasetId, searchId }: { datasetId: number; searchId: number }) {
  const session = useSession();
  // Orders loads and saves, so that a refresh replaces the decisions saved before it.
  const clock = useRef(0);
  const data = useApiData(async (signal) => {
    const startedAt = ++clock.current;
    return { ...(await loadSearch(datasetId, searchId, signal)), startedAt };
  }, [datasetId, searchId]);

  const [saved, setSaved] = useState<Record<number, SavedReview>>({});
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort>("confidence");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [, refreshDraft] = useReducer((version: number) => version + 1, 0);
  const [savingId, setSavingId] = useState<number | null>(null);
  const [saveError, setSaveError] = useState<{ id: number; error: ApiError } | null>(null);
  const [live, setLive] = useState("");
  const [showShortcuts, setShowShortcuts] = useState(false);
  const [view, setView] = useState<"full" | "clip">("full");
  const [currentTime, setCurrentTime] = useState(0);
  const [paused, setPaused] = useState(true);
  const [autoAdvance, setAutoAdvance] = useStoredBoolean("vlm-annotate.auto-advance", true);
  const [openReviewer, setOpenReviewer] = useStoredString("vlm-annotate.reviewer", "");

  const [thumbnails] = useState(() => createThumbnailStore());
  const videoRef = useRef<HTMLVideoElement>(null);
  const trackRef = useRef<HTMLDivElement>(null);
  const dragging = useRef<"start" | "end" | null>(null);
  const keyHandler = useRef<(event: KeyboardEvent) => void>(() => undefined);

  const reviewer = session.user ? session.reviewerName : openReviewer.trim() || "anonymous";

  const candidates = useMemo(
    () => (data.data ? withSavedReviews(data.data.candidates, saved, data.data.startedAt) : []),
    [data.data, saved],
  );
  const videoById = useMemo(
    () => new Map<number, Video>((data.data?.videos ?? []).map((video) => [video.id, video])),
    [data.data],
  );
  const counts = countReview(candidates);
  const videoCount = new Set(candidates.map((candidate) => candidate.video_id)).size;

  const ordered = useMemo(() => {
    const list = [...candidates];
    if (sort === "confidence") {
      list.sort((a, b) => b.score - a.score || a.video_id - b.video_id || a.start_seconds - b.start_seconds);
    } else {
      list.sort((a, b) => a.video_id - b.video_id || a.start_seconds - b.start_seconds);
    }
    return list;
  }, [candidates, sort]);
  const drafts = session.reviewDrafts;
  const draftKey = (id: number) => `${datasetId}/${searchId}/${id}`;
  const pinnedId = selectedId !== null && drafts.get(draftKey(selectedId))?.conflict !== undefined ? selectedId : null;
  const visible = useMemo(() => ordered.filter(candidate => filter === "all" ||
    reviewStatus(candidate) === filter || candidate.id === pinnedId), [ordered, filter, pinnedId]);
  const row = visible.find(candidate => candidate.id === selectedId) ?? null;
  const rowId = row?.id;
  const [detail, setDetail] = useState<Awaited<ReturnType<typeof api.getReview>> | null>(null);
  const detailRead = useRef<{ id: number; controller: AbortController } | null>(null);
  const [detailError, setDetailError] = useState<ApiError | null>(null);
  const [attempt, reloadDetail] = useReducer(value => value + 1, 0);
  // A mutation can finish on a previous mount, or after a newer read has started.
  useEffect(() => drafts.subscribe((key, failure) => {
    if (!key.startsWith(`${datasetId}/${searchId}/`)) return;
    const read = detailRead.current;
    if (read && key === draftKey(read.id)) {
      read.controller.abort();
      setDetail(null);
      if (failure) setSaveError({ id: read.id, error: failure });
      reloadDetail();
    } else {
      data.reload();
    }
  }), [drafts, datasetId, searchId, data.reload]);

  useEffect(() => {
    setDetail(null);
    setDetailError(null);
    if (rowId === undefined) return;
    const controller = new AbortController();
    detailRead.current = { id: rowId, controller };
    api.getReview(rowId, controller.signal).then(result => {
      if (!controller.signal.aborted) {
        const key = draftKey(result.candidate.id);
        if (!result.candidate.annotation || result.etag) drafts.observe(key, result.etag);
        setDetail(result);
        keepSaved(result.candidate);
      }
    }).catch(error => {
      if (!controller.signal.aborted) setDetailError(toApiError(error));
    });
    return () => {
      controller.abort();
      detailRead.current = null;
    };
  }, [rowId, attempt, datasetId, searchId, session.user?.id, data.data?.startedAt]);
  const snapshot = detail?.candidate.id === rowId ? detail : null;
  const selected = row && (snapshot?.candidate ?? row);
  const selectedVideo = selected ? videoById.get(selected.video_id) ?? null : null;
  const duration = selectedVideo?.duration_seconds ?? (selected ? selected.preview_end_seconds : 0);

  const mediaPath = selected ? (view === "full" ? videoStreamUrl(selected.video_id) : candidateClipUrl(selected.id)) : null;
  const protectedMedia = Boolean(getStoredToken());
  // Token the media cookie was minted for; protected media only gets a src once it matches.
  const [cookieToken, setCookieToken] = useState("");
  const [mediaError, setMediaError] = useState<ApiError | null>(null);
  const [mediaAttempt, bumpMediaAttempt] = useReducer((attempt: number) => attempt + 1, 0);
  // The one automatic recovery per media path, and the playback position to restore after it.
  const autoRetried = useRef<string | null>(null);
  const resumeAt = useRef<number | null>(null);
  const diagnosis = useRef<AbortController | null>(null);

  useEffect(() => {
    setMediaError(null);
    if (!mediaPath || !protectedMedia) return;
    let stale = false;
    ensureMediaSession().then(() => {
      if (!stale) setCookieToken(getStoredToken());
    }).catch(error => {
      if (!stale) setMediaError(toApiError(error));
    });
    return () => { stale = true; };
  }, [mediaPath, protectedMedia, mediaAttempt]);
  useEffect(() => () => diagnosis.current?.abort(), [mediaPath]);

  const mediaSrc = mediaPath && !mediaError && (!protectedMedia || cookieToken === getStoredToken())
    ? mediaPath : undefined;

  // A <video> hides HTTP errors: ask the server why, once, then recover or explain.
  function diagnoseMedia() {
    if (!mediaPath || !mediaSrc) return;
    const path = mediaPath;
    diagnosis.current?.abort();
    const controller = new AbortController();
    diagnosis.current = controller;
    const position = videoRef.current?.currentTime ?? 0;
    void (async () => {
      try {
        const problem = await probeMedia(path, controller.signal);
        if (controller.signal.aborted) return;
        if (problem) {
          setMediaError(problem);
        } else if (autoRetried.current === path) {
          setMediaError(new ApiError(0, "MEDIA_UNPLAYABLE", "This video can't be played in the browser (format or codec)."));
        } else {
          // The server serves it with the bearer header, so the cookie was the problem.
          autoRetried.current = path;
          await ensureMediaSession(true);
          if (controller.signal.aborted) return;
          resumeAt.current = position;
          bumpMediaAttempt();
        }
      } catch (failure) {
        if (!controller.signal.aborted) setMediaError(toApiError(failure));
      }
    })();
  }

  function retryMedia() {
    autoRetried.current = null;
    bumpMediaAttempt();
  }

  const lockedByOther = Boolean(selected && !canReview(selected, session.user));
  const decided = Boolean(selected?.annotation);
  const readOnly = lockedByOther;

  const draft = selected ? drafts.get(draftKey(selected.id)) : undefined;
  const missingTag = Boolean(snapshot?.candidate.annotation && !snapshot.etag);
  const conflict = draft?.conflict || (snapshot && !missingTag && draft && draft.base !== snapshot.etag
    ? "The saved decision changed since you started editing." : "");
  const unavailable = !snapshot || missingTag || Boolean(detailError);

  const bounds = selected ? finalBounds(selected) : { start: 0, end: 0 };
  const startText = draft?.startText ?? String(bounds.start);
  const endText = draft?.endText ?? String(bounds.end);
  const interval = reviewInterval(startText, endText, duration);
  const inputError = "error" in interval ? interval.error : "";
  const note = draft?.note ?? selected?.annotation?.note ?? "";
  const dirty = draft && ("error" in interval || interval.start !== bounds.start || interval.end !== bounds.end || note !== (selected?.annotation?.note ?? ""));
  const startValue = reviewSeconds(startText) ?? bounds.start;
  const endValue = reviewSeconds(endText) ?? bounds.end;
  const pending = selectedId !== null && drafts.isSaving(draftKey(selectedId));
  const writing = pending || savingId !== null;
  const editingDisabled = readOnly || unavailable || Boolean(conflict) || (selected !== null && savingId === selected.id);

  const loadingDecision = Boolean(selected && !snapshot && !detailError);
  const allowEarlyNote = loadingDecision && !decided && !draft?.conflict && savingId !== selected?.id;
  function editDraft(changes: Partial<ReviewDraft>) {
    if (!selected || (editingDisabled && !(allowEarlyNote && "note" in changes))) return;
    drafts.set(draftKey(selected.id), { base: snapshot?.etag ?? null, ...draft, startText, endText, note, ...changes });
    refreshDraft();
  }

  // Return to an unsubmitted edit when the same user resumes this search.
  const lastVisible = useRef({ filter, sort, ids: [] as number[] });
  useEffect(() => {
    const prev = lastVisible.current;
    lastVisible.current = { filter, sort, ids: visible.map((candidate) => candidate.id) };
    if (selected || visible.length === 0) return;
    // The selection left the filtered list (e.g. decided under "unreviewed"): take over its slot.
    const slot = selectedId !== null && prev.filter === filter && prev.sort === sort ? prev.ids.indexOf(selectedId) : -1;
    if (slot >= 0) {
      setSelectedId(visible[Math.min(slot, visible.length - 1)].id);
      return;
    }
    const first = visible.find((candidate) => drafts.get(`${datasetId}/${searchId}/${candidate.id}`))
      ?? visible.find((candidate) => !candidate.annotation) ?? visible[0];
    setSelectedId(first.id);
  }, [visible, selected, selectedId, filter, sort, drafts, datasetId, searchId]);

  // Reset the editor when the selection changes.
  useEffect(() => {
    if (!selected) return;
    setSaveError(null);
    if (draft) setLive("Unsaved review edits restored.");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id]);

  // REV-1: jump the full video to the candidate's start.
  useEffect(() => {
    const element = videoRef.current;
    if (!element || !selected || view !== "full") return undefined;
    const seek = () => {
      // After a cookie recovery, continue where playback stopped instead of the candidate start.
      element.currentTime = resumeAt.current ?? Math.max(0, finalBounds(selected).start);
      resumeAt.current = null;
    };
    if (element.readyState >= 1) seek();
    else element.addEventListener("loadedmetadata", seek, { once: true });
    return () => element.removeEventListener("loadedmetadata", seek);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id, selected?.video_id, view, mediaSrc, mediaAttempt]);

  const select = useCallback((candidate: Candidate | undefined) => {
    if (candidate) setSelectedId(candidate.id);
  }, []);

  function step(delta: number) {
    if (!selected) return;
    const index = visible.findIndex((candidate) => candidate.id === selected.id);
    select(visible[index + delta] ?? visible[index]);
  }

  function nextUnreviewed(fromId = selected?.id) {
    const index = visible.findIndex((candidate) => candidate.id === fromId);
    const after = [...visible.slice(index + 1), ...visible.slice(0, Math.max(0, index))];
    const next = after.find((candidate) => !candidate.annotation);
    if (next) select(next);
  }

  function moveBound(which: "start" | "end", seconds: number) {
    const value = moveReviewBound(seconds, duration);
    editDraft(which === "start" ? { startText: String(value) } : { endText: String(value) });
  }

  function keepSaved(candidate: Candidate, at = ++clock.current) {
    setSaved(current => {
      if (current[candidate.id]?.at > at) return current;
      return { ...current, [candidate.id]: { candidate, at } };
    });
  }

  function applyMutation(result: Awaited<ReturnType<typeof api.getReview>>) {
    keepSaved(result.candidate);
    if (detailRead.current?.id === result.candidate.id) {
      detailRead.current.controller.abort();
      setDetailError(null);
      setDetail(result);
    }
  }

  function rejectMutation(failure: unknown, candidate: Candidate, attempted: ReviewDraft) {
    const error = toApiError(failure);
    setSaveError({ id: candidate.id, error });
    const owner = error.details?.owner;
    const ownershipConflict = error.status === 403 && error.code === "REVIEW_FORBIDDEN"
      && (attempted.base !== null || typeof owner === "string");
    if (ownershipConflict || error.code === "REVIEW_CONFLICT" || error.code === "REVIEW_STALE_WRITE") {
      const conflict = ownershipConflict && owner ? `${error.message} (reviewer: ${owner})` : error.message;
      drafts.set(draftKey(candidate.id), { ...attempted, conflict });
      refreshDraft();
      // Refetch the representation and validator together. Only the user may rebase a draft.
      if (detailRead.current?.id === candidate.id) {
        setDetail(null);
        reloadDetail();
      }
    }
  }

  async function decide(verdict: "true_positive" | "false_positive") {
    if (!selected || editingDisabled || !snapshot || writing || "error" in interval) return;
    const attempted = { base: snapshot.etag, startText, endText, note, action: verdict };
    const adjusted = interval.start !== selected.start_seconds || interval.end !== selected.end_seconds;
    const origin = detailRead.current;
    const startedAt = ++clock.current;
    const finish = drafts.beginMutation(draftKey(selected.id));
    setSavingId(selected.id);
    setSaveError(null);
    try {
      const result = await api.upsertAnnotation(selected.id, {
        verdict,
        ...(adjusted ? { corrected_start_seconds: interval.start, corrected_end_seconds: interval.end } : {}),
        note: note.trim(),
        ...(session.user ? {} : { reviewer }),
      }, snapshot.etag);
      const reconcile = detailRead.current !== origin;
      if (!finish(reconcile)) return;
      drafts.delete(draftKey(selected.id));
      // While another row is selected, keep this row usable until the refreshed list arrives.
      // A newer detail observation takes precedence over this delayed response.
      if (reconcile) keepSaved(result.candidate, startedAt);
      else applyMutation(result);
      setLive(`Candidate ${verdict === "true_positive" ? "accepted" : "rejected"}.`);
      if (autoAdvance && !reconcile) {
        const index = visible.findIndex((candidate) => candidate.id === selected.id);
        const after = [...visible.slice(index + 1), ...visible.slice(0, index)];
        const next = after.find((candidate) => candidate.id !== selected.id && !candidate.annotation);
        if (next) setSelectedId((current) => current === selected.id ? next.id : current);
      }
    } catch (failure) {
      if (finish(detailRead.current !== origin, toApiError(failure))) rejectMutation(failure, selected, attempted);
    } finally {
      setSavingId(null);
    }
  }

  /** Clear a decision: the candidate goes back to "unreviewed" and can be redone. */
  async function resetDecision() {
    if (!selected || editingDisabled || !snapshot?.etag || writing) return;
    const origin = detailRead.current;
    const startedAt = ++clock.current;
    const finish = drafts.beginMutation(draftKey(selected.id));
    setSavingId(selected.id);
    setSaveError(null);
    const attempted = { base: snapshot.etag, startText, endText, note, action: "clear" as const };
    try {
      await api.deleteAnnotation(selected.id, snapshot.etag);
      const reconcile = detailRead.current !== origin;
      if (!finish(reconcile)) return;
      drafts.delete(draftKey(selected.id));
      const cleared = withAnnotation(selected, null);
      if (reconcile) keepSaved(cleared, startedAt);
      else applyMutation({ candidate: cleared, etag: null });
      setLive("Decision cleared. Candidate is unreviewed again.");
    } catch (failure) {
      if (finish(detailRead.current !== origin, toApiError(failure))) rejectMutation(failure, selected, attempted);
    } finally {
      setSavingId(null);
    }
  }

  function togglePlay() {
    const element = videoRef.current;
    if (!element) return;
    if (element.paused) void element.play().catch(() => undefined);
    else element.pause();
  }

  keyHandler.current = (event: KeyboardEvent) => {
    if (showShortcuts || isTyping(event.target) || event.metaKey || event.ctrlKey || event.altKey) return;
    const key = event.key;
    if (key === "a" || key === "A" || key === "j" || key === "J") {
      event.preventDefault();
      void decide("true_positive");
    } else if (key === "r" || key === "R" || key === "f" || key === "F") {
      event.preventDefault();
      void decide("false_positive");
    } else if (key === "n" || key === "N") {
      event.preventDefault();
      nextUnreviewed();
    } else if (key === "ArrowDown") {
      event.preventDefault();
      step(1);
    } else if (key === "ArrowUp") {
      event.preventDefault();
      step(-1);
    } else if (key === " ") {
      event.preventDefault();
      togglePlay();
    } else if (key === "?") {
      event.preventDefault();
      setShowShortcuts(true);
    }
  };

  useEffect(() => {
    const listener = (event: KeyboardEvent) => keyHandler.current(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  // --- zoomed adjustment track --------------------------------------------- //
  const span = selected ? Math.max(selected.end_seconds - selected.start_seconds, 1) : 1;
  const pad = Math.max(5, span);
  const windowStart = selected ? Math.max(0, Math.min(selected.start_seconds, startValue) - pad) : 0;
  const windowEnd = selected
    ? Math.min(duration || selected.end_seconds + pad, Math.max(selected.end_seconds, endValue) + pad)
    : 1;
  const windowLength = Math.max(windowEnd - windowStart, 0.1);
  const toPct = (time: number) => percent((time - windowStart) / windowLength, 2);

  function timeFromPointer(clientX: number): number {
    const rect = trackRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return windowStart;
    const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
    return windowStart + ratio * windowLength;
  }

  function onHandleDown(which: "start" | "end", event: ReactPointerEvent<HTMLSpanElement>) {
    if (editingDisabled) return;
    event.preventDefault();
    event.stopPropagation();
    dragging.current = which;
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function onHandleMove(event: ReactPointerEvent<HTMLSpanElement>) {
    if (!dragging.current) return;
    const time = timeFromPointer(event.clientX);
    if (dragging.current === "start") moveBound("start", Math.min(time, endValue - 0.1));
    else moveBound("end", Math.max(time, startValue + 0.1));
  }

  function onHandleUp() {
    dragging.current = null;
  }

  function onTrackClick(event: ReactMouseEvent<HTMLDivElement>) {
    const element = videoRef.current;
    if (!element || view !== "full") return;
    element.currentTime = timeFromPointer(event.clientX);
  }

  // ------------------------------------------------------------------------ //

  if (data.loading && !data.data) {
    return (
      <div className="page">
        <Loading label="Loading candidates…" />
      </div>
    );
  }
  if (!data.data) {
    return (
      <div className="page">
        {data.error ? (
          <ErrorNotice error={data.error} onRetry={data.reload} />
        ) : (
          <Notice tone="warning">This search does not exist anymore.</Notice>
        )}
      </div>
    );
  }

  const { dataset, search, jobs, partialError, changed } = data.data;
  const adapters = summarizeSearch(jobs).adapters;
  const reviewed = counts.accepted + counts.rejected;
  // When the list changed while it loaded, the server's total is stale: only the loaded count is known.
  const hidden = changed ? 0 : hiddenCandidates(search, candidates);
  const sameVideo = selected ? candidates.filter((candidate) => candidate.video_id === selected.video_id) : [];
  const adjusted =
    selected &&
    (startValue !== selected.start_seconds || endValue !== selected.end_seconds);
  const position = selected ? visible.findIndex((candidate) => candidate.id === selected.id) + 1 : 0;

  return (
    <div className="review">
      <AriaLive message={live} />
      <header className="review__header">
        <div className="review__title">
          <div className="crumbs small">
            <a href={`#/workspace/datasets/${datasetId}`}>{dataset.name}</a>
            <span>/</span>
            <a href={`#/workspace/datasets/${datasetId}/searches/${searchId}`}>{search.title || search.prompt}</a>
          </div>
          <div className="review__prompt">
            <span className="muted">Is this: </span>“{search.prompt}”
          </div>
        </div>
        <div className="review__progress">
          <div className="row-between small tabular">
            <strong>
              {reviewed} of {counts.all} reviewed
            </strong>
            <span className="muted">
              {counts.accepted} accepted · {counts.rejected} rejected
            </span>
          </div>
          <div className="split-bar" aria-hidden="true">
            <span className="split-bar__ok" style={{ width: percent(counts.all ? counts.accepted / counts.all : 0, 2) }} />
            <span className="split-bar__bad" style={{ width: percent(counts.all ? counts.rejected / counts.all : 0, 2) }} />
          </div>
        </div>
        <button
          type="button"
          className="btn btn-secondary btn-icon"
          aria-label="Keyboard shortcuts"
          title="Keyboard shortcuts (?)"
          onClick={() => setShowShortcuts(true)}
        >
          <Icon name="keyboard" size={17} />
        </button>
      </header>

      {(hidden > 0 || partialError) && (
        <Notice
          tone={partialError ? "warning" : undefined}
          title={hidden > 0 ? `Showing ${candidates.length} of ${search.candidates_total} candidates` : "Some candidates may be missing"}
        >
          {partialError
            ? `${partialLoadMessage(partialError)} The ones shown can be reviewed. `
            : "The search found more candidates after this list was loaded. "}
          <button type="button" className="btn btn-secondary btn-sm" disabled={data.loading} onClick={data.reload}>
            {data.loading ? "Loading…" : partialError ? "Retry" : "Refresh"}
          </button>
        </Notice>
      )}
      {data.error ? <ErrorNotice error={data.error} onRetry={data.reload} title="Refresh failed" /> : null}
      {adapters.includes("mock") ? (
        <div className="banner-mock" role="status">
          <strong>Mock candidates.</strong> This search used the mock model: no video pixels were analysed, so
          timestamps and scores are placeholders.
        </div>
      ) : null}

      <div className="review__body">
        <aside className="review__list" aria-label="Candidates">
          <div className="review__filters">
            <div className="seg-filter" role="tablist" aria-label="Filter by review status">
              {FILTERS.map((item) => (
                <button
                  key={item.value}
                  type="button"
                  role="tab"
                  aria-selected={filter === item.value}
                  className={filter === item.value ? "seg-filter__opt is-on" : "seg-filter__opt"}
                  onClick={() => {
                    if (item.value !== filter && item.value !== "all" && selected && reviewStatus(selected) !== item.value) {
                      setSelectedId(null);
                    }
                    setFilter(item.value);
                  }}
                >
                  <span>{item.label}</span>
                  <span className="tabular strong">{counts[item.value]}</span>
                </button>
              ))}
            </div>
            <div className="row-between small muted">
              <span className="tabular">
                {visible.length} {visible.length === 1 ? "candidate" : "candidates"} · {videoCount}{" "}
                {videoCount === 1 ? "video" : "videos"}
              </span>
              <span className="row">
                Sort
                {(["confidence", "time"] as Sort[]).map((value) => (
                  <button
                    key={value}
                    type="button"
                    className={sort === value ? "sort-opt is-on" : "sort-opt"}
                    onClick={() => setSort(value)}
                  >
                    {value === "confidence" ? "Confidence" : "Time"}
                  </button>
                ))}
              </span>
            </div>
          </div>

          <ol className="cand-list">
            {visible.map((candidate) => {
              const bounds = finalBounds(candidate);
              const video = videoById.get(candidate.video_id);
              const status = reviewStatus(candidate);
              const lock = !canReview(candidate, session.user);
              return (
                <li key={candidate.id}>
                  <button
                    type="button"
                    className={candidate.id === selectedId ? "cand is-current" : "cand"}
                    aria-current={candidate.id === selectedId ? "true" : undefined}
                    onClick={() => select(candidate)}
                  >
                    <CandidateThumbnail candidate={candidate} store={thumbnails} label={formatClock(bounds.start)} />
                    <span className="cand__body">
                      <span className="cand__line">
                        <span className="truncate">{video?.original_filename ?? `Video ${candidate.video_id}`}</span>
                        <span className="tabular muted">
                          {formatClock(bounds.start)}–{formatClock(bounds.end)}
                        </span>
                      </span>
                      <span className="cand__line">
                        <span className="conf" title="Model confidence (not calibrated)">
                          <span className="conf__bar">
                            <span style={{ width: percent(Math.min(1, Math.max(0, candidate.score))) }} />
                          </span>
                          {formatScore(candidate.score)}
                          {candidate.annotation?.corrected_start_seconds != null ? " · adjusted" : ""}
                        </span>
                        <span className="row">
                          {lock ? <Icon name="lock" size={12} className="muted" /> : null}
                          <ReviewChip status={status} />
                        </span>
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
          {visible.length === 0 && candidates.length > 0 ? (
            <div className="review__empty-filter">
              <span>No candidates match this filter.</span>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setFilter("all")}>
                Show all
              </button>
            </div>
          ) : null}
        </aside>

        <section className="review__detail" aria-label="Selected candidate">
          {candidates.length === 0 ? (
            <div className="page">
              <EmptyState title="No candidates to review">This search didn’t return any clips.</EmptyState>
            </div>
          ) : null}

          {counts.unreviewed === 0 && candidates.length > 0 && hidden === 0 ? (
            <Notice tone="ok" title="All candidates reviewed">
              {counts.accepted} accepted, {counts.rejected} rejected. You can still open a candidate to change or clear its decision.{" "}
              {session.canManage ? <a href={`#/export?dataset=${datasetId}`}>Export the dataset</a> : null}
            </Notice>
          ) : null}

          {selected && selectedVideo ? (
            <>
              {loadingDecision && <div role="status"><strong>Loading saved decision…</strong> Accept and Reject (A/R) will be available after the ownership check if you can review this candidate.</div>}
              <div className="player">
                <div className="player__bar">
                  <span className="small">
                    {selectedVideo.original_filename} · {view === "full" ? "Full video" :
                      `Stored preview ${formatTimestamp(selected.preview_start_seconds)}–${formatTimestamp(selected.preview_end_seconds)}`}
                  </span>
                  <div className="seg-mini" role="group" aria-label="Player view">
                    <button
                      type="button"
                      className={view === "full" ? "is-on" : ""}
                      aria-pressed={view === "full"}
                      onClick={() => setView("full")}
                    >
                      Full video
                    </button>
                    <button
                      type="button"
                      className={view === "clip" ? "is-on" : ""}
                      aria-pressed={view === "clip"}
                      disabled={selected.clip_status !== "ready"}
                      title={selected.clip_status !== "ready" ? `Preview ${selected.clip_status}` : undefined}
                      onClick={() => setView("clip")}
                    >
                      Proposal preview
                    </button>
                  </div>
                </div>
                {mediaError && <ErrorNotice error={mediaError} title="Could not load media" onRetry={retryMedia} />}
                {mediaPath && !mediaSrc && !mediaError && <Loading label="Loading video…" />}
                <video
                  key={`${view === "full" ? `v-${selected.video_id}` : `c-${selected.id}`}-${mediaAttempt}`}
                  ref={videoRef}
                  className="player__video"
                  src={mediaSrc}
                  controls
                  preload="metadata"
                  onError={diagnoseMedia}
                  loop={view === "clip"}
                  onLoadedMetadata={(event) => {
                    setCurrentTime(event.currentTarget.currentTime);
                    setPaused(event.currentTarget.paused);
                  }}
                  onTimeUpdate={(event) => setCurrentTime(event.currentTarget.currentTime)}
                  onSeeked={(event) => setCurrentTime(event.currentTarget.currentTime)}
                  onPlay={() => setPaused(false)}
                  onPause={() => setPaused(true)}
                />
              </div>

              <div className="player__meta small">
                <button type="button" className="btn btn-secondary btn-icon btn-sm" onClick={togglePlay} aria-label={paused ? "Play" : "Pause"}>
                  <Icon name={paused ? "play" : "pause"} size={14} />
                </button>
                <span className="tabular">{formatTimestamp(view === "full" ? currentTime : selected.preview_start_seconds + currentTime)}</span>
                <span className="muted">Space to play / pause</span>
                <span className="push-right muted">
                  Confidence <strong className="tabular">{formatScore(selected.score)}</strong>
                </span>
              </div>

              <div className="timeline">
                <div className="row-between small muted">
                  <span>{selectedVideo.original_filename} · full video</span>
                  <span className="tabular">{formatClock(duration)}</span>
                </div>
                <div className="timeline__full" aria-hidden="true">
                  {sameVideo.map((candidate) => {
                    const bounds = finalBounds(candidate);
                    return (
                      <span
                        key={candidate.id}
                        className={candidate.id === selected.id ? "tl-block is-current" : `tl-block tl-block--${reviewStatus(candidate)}`}
                        style={{
                          left: percent(duration ? bounds.start / duration : 0, 2),
                          width: percent(duration ? Math.max(bounds.end - bounds.start, 0.2) / duration : 0, 2),
                        }}
                      />
                    );
                  })}
                  {view === "full" && duration ? (
                    <span className="tl-head" style={{ left: percent(currentTime / duration, 2) }} />
                  ) : null}
                </div>

                <ul className="timeline-legend small" role="list" aria-label="Video timeline legend">
                  <li><i className="tl-block is-current" />Selected</li>
                  <li><i className="tl-block" />Unreviewed</li>
                  <li><i className="tl-block tl-block--accepted" />Accepted</li>
                  <li><i className="tl-block tl-block--rejected" />Rejected</li>
                  {view === "full" && <li><i className="tl-head" />Playback position</li>}
                </ul>
                <div className="row-between small muted">
                  <span>{readOnly ? "Start and end" : "Adjust start and end — drag the handles"}</span>
                  {adjusted && !readOnly && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      disabled={editingDisabled}
                      onClick={() => editDraft({ startText: String(selected.start_seconds), endText: String(selected.end_seconds) })}
                    >
                      Reset
                    </button>
                  )}
                </div>
                <ul className="timeline-legend small" role="list" aria-label="Bounds legend">
                  <li><i className="track__orig" />Model proposal · {formatTimestamp(selected.start_seconds)}–{formatTimestamp(selected.end_seconds)}</li>
                  <li><i className="track__sel" />{adjusted ? "Edited annotation bounds" : "Annotation bounds"}</li>
                </ul>
                <div
                  ref={trackRef}
                  className={readOnly ? "track is-readonly" : "track"}
                  onClick={onTrackClick}
                  role="presentation"
                >
                  <span
                    className="track__orig"
                    style={{ left: toPct(selected.start_seconds), width: percent((selected.end_seconds - selected.start_seconds) / windowLength, 2) }}
                  />
                  <span
                    className="track__sel"
                    style={{ left: toPct(startValue), width: percent(Math.max(endValue - startValue, 0) / windowLength, 2) }}
                  />
                  {view === "full" && currentTime >= windowStart && currentTime <= windowEnd ? (
                    <span className="track__head" style={{ left: toPct(currentTime) }} />
                  ) : null}
                  {(["start", "end"] as const).map((which) => (
                    <span
                      key={which}
                      role="slider"
                      tabIndex={editingDisabled ? -1 : 0}
                      aria-label={which === "start" ? "Event start" : "Event end"}
                      aria-valuemin={0}
                      aria-valuemax={duration}
                      aria-valuenow={which === "start" ? startValue : endValue}
                      aria-valuetext={formatTimestamp(which === "start" ? startValue : endValue)}
                      aria-disabled={editingDisabled}
                      className={`track__handle track__handle--${which}`}
                      style={{ left: toPct(which === "start" ? startValue : endValue) }}
                      onPointerDown={(event) => onHandleDown(which, event)}
                      onPointerMove={onHandleMove}
                      onPointerUp={onHandleUp}
                      onClick={(event) => event.stopPropagation()}
                      onKeyDown={(event) => {
                        if (editingDisabled) return;
                        const delta = event.key === "ArrowLeft" ? -0.1 : event.key === "ArrowRight" ? 0.1 : 0;
                        if (!delta) return;
                        event.preventDefault();
                        event.stopPropagation();
                        if (which === "start") moveBound("start", startValue + delta);
                        else moveBound("end", endValue + delta);
                      }}
                    />
                  ))}
                </div>
                <div className="row-between small muted tabular">
                  <span>{formatClock(windowStart)}</span>
                  <span>{formatClock((windowStart + windowEnd) / 2)}</span>
                  <span>{formatClock(windowEnd)}</span>
                </div>

                <div className="bounds">
                  {(["start", "end"] as const).map((which) => (
                    <div className="field" key={which}>
                      <label htmlFor={`bound-${which}`}>{which === "start" ? "Start (s)" : "End (s)"}</label>
                      <div className="stepper">
                        <button
                          type="button"
                          className="btn btn-secondary btn-icon"
                          disabled={editingDisabled}
                          aria-label={`${which} minus half a second`}
                          onClick={() =>
                            moveBound(which, (which === "start" ? startValue : endValue) - STEP)
                          }
                        >
                          −
                        </button>
                        <input
                          id={`bound-${which}`}
                          className="input tabular"
                          inputMode="decimal"
                          aria-invalid={Boolean(inputError)}
                          aria-describedby={inputError ? "review-interval-error" : undefined}
                          disabled={editingDisabled}
                          value={which === "start" ? startText : endText}
                          onChange={(event) => {
                            const value = event.target.value;
                            editDraft(which === "start" ? { startText: value } : { endText: value });
                          }}
                          onKeyDown={(event) => {
                            if (event.key === "Enter") (event.target as HTMLInputElement).blur();
                          }}
                        />
                        <button
                          type="button"
                          className="btn btn-secondary btn-icon"
                          disabled={editingDisabled}
                          aria-label={`${which} plus half a second`}
                          onClick={() =>
                            moveBound(which, (which === "start" ? startValue : endValue) + STEP)
                          }
                        >
                          +
                        </button>
                      </div>
                    </div>
                  ))}
                  <div className="bounds__len muted small tabular">
                    {!inputError && <>{dirty ? "Unsaved annotation" : decided ? "Saved annotation" : "Annotation bounds"} · {formatTimestamp(startValue)}–{formatTimestamp(endValue)} · length {(endValue - startValue).toFixed(1)} s</>}
                  </div>
                </div>
                {inputError ? <div id="review-interval-error" role="alert" className="field-error">{inputError}</div> : null}
              </div>

              {lockedByOther ? (
                <Notice tone="warning" title="Reviewed by someone else">
                  This decision is read-only for your account.
                </Notice>
              ) : null}

              {decided && selected.annotation ? (
                <div className="review-decision-current">
                  <Notice
                    tone={selected.annotation.verdict === "true_positive" ? "ok" : "danger"}
                    title={`${reviewStatus(selected) === "accepted" ? "Accepted" : "Rejected"} ${readOnly ? "— read-only" : "— you can change this decision"}`}
                  >
                    By {selected.annotation.reviewer || "anonymous"}
                    {selected.annotation.note ? ` · “${selected.annotation.note}”` : ""}
                  </Notice>
                  {!readOnly ? (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      disabled={editingDisabled || writing}
                      onClick={() => void resetDecision()}
                    >
                      Clear decision (mark unreviewed)
                    </button>
                  ) : null}
                </div>
              ) : null}

              {!readOnly ? (
                <div className="decide">
                  <button
                    type="button"
                    className="decide__btn decide__btn--reject blueprint"
                    disabled={editingDisabled || writing || Boolean(inputError)}
                    onClick={() => void decide("false_positive")}
                    aria-label="Reject candidate (R)"
                  >
                    <Icon name="cross" size={18} />
                    {decided && selected?.annotation?.verdict === "false_positive" ? "Keep rejected" : "Reject"}
                    <kbd>R</kbd>
                  </button>
                  <button
                    type="button"
                    className="decide__btn decide__btn--accept blueprint"
                    disabled={editingDisabled || writing || Boolean(inputError)}
                    onClick={() => void decide("true_positive")}
                    aria-label="Accept candidate (A)"
                  >
                    <Icon name="check" size={18} />
                    {decided && selected?.annotation?.verdict === "true_positive" ? "Keep accepted" : "Accept"}
                    <kbd>A</kbd>
                  </button>
                </div>
              ) : null}
              {detailError && <ErrorNotice error={detailError} title="Could not reload the saved decision" onRetry={reloadDetail} />}
              {missingTag && <Notice tone="warning" title="Saved version unavailable">
                <button type="button" className="btn btn-secondary btn-sm" onClick={reloadDetail}>Reload decision</button>
              </Notice>}
              {pending && !conflict && <div role="status">Saving decision…</div>}
              {conflict && draft && <Notice tone="warning" title={pending ? "Waiting for save confirmation" : "Your draft is preserved"}>
                <p>{!pending && conflict} {draft.action && `Attempted action: ${draft.action === "true_positive" ? "Accept" : draft.action === "false_positive" ? "Reject" : "Clear"}.`}</p>
                {snapshot && <p>Current saved decision: {snapshot.candidate.annotation
                  ? `${snapshot.candidate.annotation.verdict === "true_positive" ? "Accepted" : "Rejected"} by ${snapshot.candidate.annotation.reviewer} · ${finalBounds(snapshot.candidate).start}–${finalBounds(snapshot.candidate).end}s${snapshot.candidate.annotation.note ? ` · ${snapshot.candidate.annotation.note}` : ""}`
                  : "Unreviewed"}.</p>}
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => {
                  drafts.delete(draftKey(selected.id)); setSaveError(null); refreshDraft();
                }}>Discard local draft</button>
                {!readOnly && !unavailable && <button type="button" className="btn btn-secondary btn-sm" onClick={() => {
                  drafts.set(draftKey(selected.id), { ...draft, base: snapshot!.etag, conflict: "" });
                  setSaveError(null); refreshDraft();
                }}>Use my draft with this version</button>}
              </Notice>}
              {saveError?.id === selected.id ? <ErrorNotice error={saveError.error} title="The decision was not saved" /> : null}

              <div className="review__nav">
                <button type="button" className="btn btn-secondary" onClick={() => step(-1)}>
                  ↑ Previous
                </button>
                <button type="button" className="btn btn-secondary" onClick={() => step(1)}>
                  ↓ Next
                </button>
                <button type="button" className="btn btn-secondary" onClick={() => nextUnreviewed()}>
                  Next unreviewed <kbd>N</kbd>
                </button>
                <label className="check small">
                  <input
                    type="checkbox"
                    checked={autoAdvance}
                    onChange={(event) => setAutoAdvance(event.target.checked)}
                  />
                  Go to the next unreviewed after a decision
                </label>
                <span className="push-right muted small tabular">
                  {position} of {visible.length}
                </span>
              </div>

              <div className="review__extra">
                <div className="field">
                  <label htmlFor="review-note">Note</label>
                  <textarea
                    id="review-note"
                    className="input"
                    value={note}
                    disabled={editingDisabled && !allowEarlyNote}
                    maxLength={2000}
                    onChange={(event) => {
                      const value = event.target.value;
                      editDraft({ note: value });
                    }}
                    placeholder="Optional — e.g. forklift partly hidden by a shelf"
                  />
                  {!session.user ? (
                    <>
                      <label htmlFor="review-reviewer" className="spaced">
                        Reviewer name <span className="muted">(development mode, no account)</span>
                      </label>
                      <input
                        id="review-reviewer"
                        className="input"
                        value={openReviewer}
                        maxLength={100}
                        onChange={(event) => setOpenReviewer(event.target.value)}
                        placeholder="anonymous"
                      />
                    </>
                  ) : null}
                </div>
                <dl className="facts">
                  <dt>Video</dt>
                  <dd>{selectedVideo.original_filename}</dd>
                  <dt>Model times</dt>
                  <dd className="tabular">
                    {formatTimestamp(selected.start_seconds)} – {formatTimestamp(selected.end_seconds)}
                  </dd>
                  <dt>Status</dt>
                  <dd>{reviewStatus(selected)}</dd>
                  <dt>Candidate</dt>
                  <dd className="tabular">#{selected.id}</dd>
                  {selected.model_notes ? (
                    <>
                      <dt>Model notes</dt>
                      <dd>{selected.model_notes}</dd>
                    </>
                  ) : null}
                </dl>
              </div>
            </>
          ) : null}
        </section>
      </div>

      {showShortcuts ? (
        <Dialog
          title="Keyboard shortcuts"
          onClose={() => setShowShortcuts(false)}
          actions={
            <button type="button" className="btn btn-secondary" onClick={() => setShowShortcuts(false)}>
              Close
            </button>
          }
        >
          <div className="shortcuts">
            {SHORTCUTS.map(([key, label]) => (
              <div key={key} className="shortcuts__row">
                <kbd>{key}</kbd>
                <span>{label}</span>
              </div>
            ))}
          </div>
        </Dialog>
      ) : null}
    </div>
  );
}
