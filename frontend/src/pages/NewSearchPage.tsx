import { useRef, useState } from "react";

import { ErrorNotice, Frame, Loading, Notice, PageHeader } from "../components/ui";
import { ApiError, api, toApiError } from "../lib/api";
import { useApiData, useStatusPolling } from "../lib/hooks";
import { prepareSearch } from "../lib/operations";
import { adapterOptionLabel, isMockAdapter, MOCK_ADAPTER_DISCLOSURE } from "../lib/mockLabel";
import { buildRefinePayload, REFINE_TIMEOUT_MS, refineTimeoutError } from "../lib/promptRefine";
import { navigate } from "../lib/router";
import { promptTitle } from "../lib/search";
import type { PromptRefineResult } from "../types";

/** Example prompts from the customer (Requirements Definition v1.2, PR-1; CE). */
const EXAMPLES = [
  "A person opens a door.",
  "A person enters the zone marked by orange lines on the floor.",
  "A person is putting on a helmet.",
  "A person washes their hands at the sink.",
];

async function load(datasetId: number, signal: AbortSignal) {
  const [dataset, videos, adapters] = await Promise.all([
    api.getDataset(datasetId, signal),
    api.listVideos(datasetId, signal),
    api.listAdapters(signal),
  ]);
  return { dataset, videos, adapters };
}

export function NewSearchPage({ datasetId }: { datasetId: number }) {
  const data = useApiData((signal) => load(datasetId, signal), [datasetId]);
  const [prompt, setPrompt] = useState("");
  const [name, setName] = useState("");
  const [adapter, setAdapter] = useState("");
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const [pending, setPending] = useState<ReturnType<typeof prepareSearch> | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [instructions, setInstructions] = useState("");
  const [refining, setRefining] = useState(false);
  const [refinement, setRefinement] = useState<PromptRefineResult | null>(null);
  const [refineError, setRefineError] = useState<ApiError | null>(null);

  // An upload still in flight has no Video row yet (the backend creates it as `ready` when the POST ends), so
  // keep refreshing until a video is ready and none is still processing. Reloads keep the form state.
  const videosNow = data.data?.videos;
  const settled =
    !!videosNow &&
    videosNow.some((video) => video.status === "ready") &&
    !videosNow.some((video) => video.status === "uploaded");
  useStatusPolling(data, !!videosNow && !settled, 3000);

  if (data.loading && !data.data) {
    return (
      <div className="page">
        <Loading />
      </div>
    );
  }
  if (!data.data) {
    return (
      <div className="page">
        {data.error ? <ErrorNotice error={data.error} onRetry={data.reload} /> : null}
      </div>
    );
  }

  const { dataset, videos, adapters } = data.data;
  const ready = videos.filter((video) => video.status === "ready");
  const chosenAdapter = adapter || adapters.default;
  const adapterInfo = adapters.adapters.find((item) => item.name === chosenAdapter) ?? null;
  const hasUnavailableRealAdapter = adapters.adapters.some(
    (item) => !item.available && (item.name === "gemini" || item.name === "videojev"),
  );
  const trimmed = prompt.trim();
  const autoTitle = promptTitle(trimmed);
  const canSubmit = pending !== null || (trimmed.length >= 3 && ready.length > 0);
  const lockInputs = busy || pending !== null;

  async function improvePrompt() {
    if (trimmed.length < 3 || refining || lockInputs) return;
    setRefining(true);
    setRefineError(null);
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REFINE_TIMEOUT_MS);
    try {
      // One click uses the backend's built-in VLM system rewrite.  The custom
      // instruction is optional and only sent when the user actually supplies it.
      setRefinement(await api.refinePrompt(buildRefinePayload(trimmed, instructions), controller.signal));
    } catch (failure) {
      if (controller.signal.aborted) {
        const timeout = refineTimeoutError();
        setRefineError(new ApiError(timeout.status, timeout.code, timeout.message));
      } else {
        setRefineError(toApiError(failure));
      }
    } finally {
      window.clearTimeout(timer);
      setRefining(false);
    }
  }

  async function run() {
    if (submitting.current || !canSubmit) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      const launch = pending ?? prepareSearch(datasetId, {
        prompt: trimmed, title: name.trim() || undefined, adapter_name: chosenAdapter,
      });
      setPending(() => launch);
      const search = await launch();
      navigate(`/workspace/datasets/${datasetId}/searches/${search.id}`);
    } catch (failure) {
      const error = toApiError(failure);
      if (error.status >= 400 && error.status < 500) setPending(null);
      setError(error);
      setBusy(false);
      submitting.current = false;
    }
  }

  return (
    <div className="page page--narrow">
      <PageHeader
        back={{ href: `#/workspace/datasets/${datasetId}`, label: dataset.name }}
        title="New search"
        subtitle={ready.length > 0 ? `Runs on ${ready.length} ready ${ready.length === 1 ? "video" : "videos"} in ${dataset.name}.` : undefined}
      />
      {ready.length === 0 ? (
        <Notice tone="warning" title="No video to search">
          Upload at least one video to this dataset first. If an upload is still in progress, this page
          updates by itself when the video is ready.
        </Notice>
      ) : null}
      {ready.length > 0 && ready.length < videos.length ? (
        <Notice>Videos that are not ready yet are not included in this search.</Notice>
      ) : null}
      <Frame className="form-frame">
        <form
          className="stack"
          onSubmit={(event) => {
            event.preventDefault();
            void run();
          }}
        >
          <div className="field">
            <label htmlFor="search-prompt">Describe the action</label>
            <textarea
              id="search-prompt"
              className="input input--prompt"
              value={prompt}
              maxLength={5000}
              disabled={lockInputs}
              onChange={(event) => setPrompt(event.target.value)}
              placeholder="e.g. A person is putting on a helmet."
            />
          </div>
          <div className="muted small">
            Describe one action that lasts from a moment to about a minute. A full paragraph that explains what
            counts as the event is fine. Plain language works best.
          </div>
          <div className="stack-sm">
            <span className="muted small">Examples</span>
            <div className="chips-row">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  type="button"
                  className="example-chip"
                  disabled={lockInputs}
                  onClick={() => setPrompt(example)}
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
          <div className="field">
            <div className="row">
              <button
                type="button"
                className="btn btn-secondary"
                aria-busy={refining}
                disabled={trimmed.length < 3 || refining || lockInputs}
                onClick={() => void improvePrompt()}
              >
                {refining ? "Improving…" : "Improve prompt"}
              </button>
              <span className="muted small">
                Uses Gemini to make your description clearer and more visual. Review, apply, or discard the
                suggestion—you can still edit your prompt before running the search.
              </span>
            </div>
            <details className="refine-custom">
              <summary className="muted small">Custom rewrite instruction (optional)</summary>
              <label className="sr-only" htmlFor="search-instructions">
                Custom rewrite instruction (optional)
              </label>
              <input
                id="search-instructions"
                className="input"
                value={instructions}
                maxLength={1000}
                disabled={lockInputs || refining}
                onChange={(event) => setInstructions(event.target.value)}
                placeholder="Optional: extra guidance for this rewrite only (e.g. keep the original language)"
              />
              <span className="muted small">
                Leave empty to use the built-in instruction. This field never becomes part of the search prompt.
              </span>
            </details>
          </div>
          {refineError ? (
            <ErrorNotice error={refineError} title="Prompt improvement failed — your prompt is unchanged" />
          ) : null}
          {refinement ? (
            <div className="prompt-refine" role="status" aria-live="polite">
              <div className="section-title">
                <h3>Improved prompt</h3>
                <span className="muted small">
                  {refinement.model ? `Gemini · ${refinement.model}` : "Suggested rewrite"}
                </span>
              </div>
              <textarea
                className="input input--prompt"
                readOnly
                rows={4}
                value={refinement.refined_prompt}
                aria-label="Improved prompt"
              />
              {refinement.improvements.length > 0 ? (
                <div className="stack-sm">
                  <span className="label">What changed</span>
                  <ul className="prompt-refine__list">
                    {refinement.improvements.map((item) => <li key={item}>{item}</li>)}
                  </ul>
                </div>
              ) : null}
              {refinement.suggestions.length > 0 ? (
                <div className="stack-sm">
                  <span className="label">Optional follow-ups</span>
                  <ul className="prompt-refine__list">
                    {refinement.suggestions.map((item) => <li key={item}>{item}</li>)}
                  </ul>
                </div>
              ) : null}
              <div className="row">
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => {
                    setPrompt(refinement.refined_prompt);
                    setRefinement(null);
                  }}
                >
                  Apply to prompt
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => setRefinement(null)}
                >
                  Discard
                </button>
              </div>
            </div>
          ) : null}
          <div className="field">
            <label htmlFor="search-name">
              Short name <span className="muted">(optional)</span>
            </label>
            <input
              id="search-name"
              className="input"
              maxLength={190}
              value={name}
              disabled={lockInputs}
              onChange={(event) => setName(event.target.value)}
              placeholder={trimmed ? autoTitle : "Generated from the prompt"}
            />
          </div>
          <div className="field">
            <label htmlFor="search-model">Detection model</label>
            <select
              id="search-model"
              className="input"
              value={chosenAdapter}
              disabled={lockInputs}
              onChange={(event) => setAdapter(event.target.value)}
            >
              {adapters.adapters.map((item) => (
                <option key={item.name} value={item.name} disabled={!item.available}>
                  {adapterOptionLabel(item.name, item.version)}
                  {item.available ? "" : " (unavailable)"}
                  {item.default ? " (default)" : ""}
                </option>
              ))}
            </select>
            {isMockAdapter(chosenAdapter) ? (
              <span className="muted small" role="note">
                {MOCK_ADAPTER_DISCLOSURE}
              </span>
            ) : null}
            {hasUnavailableRealAdapter ? (
              <span className="muted small">
                Unavailable models require server configuration.
              </span>
            ) : null}
          </div>
          {adapterInfo?.requires_gpu ? (
            <Notice>
              Runs on the server GPU; processing may take several minutes per video.
            </Notice>
          ) : null}
          {error ? (
            <ErrorNotice
              error={error}
              title="Search launch could not be confirmed"
            />
          ) : null}
          <div className="form-actions">
            <button
              type="submit"
              className="btn btn-primary btn-lg"
              disabled={!canSubmit || busy}
            >
              {busy ? "Starting…" : pending ? "Retry starting search" : "Run search"}
            </button>
            <a className="btn btn-ghost" href={`#/workspace/datasets/${datasetId}`}>
              Cancel
            </a>
            <span className="muted small push-right">
              Long videos run in the background—you can leave this page and return anytime.
            </span>
          </div>
        </form>
      </Frame>
    </div>
  );
}
