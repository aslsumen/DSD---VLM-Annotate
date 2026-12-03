import { useRef, useState } from "react";

import { ErrorNotice, Frame, Loading, Notice, PageHeader } from "../components/ui";
import { api, toApiError, type ApiError } from "../lib/api";
import { useApiData, useStatusPolling } from "../lib/hooks";
import { prepareSearch } from "../lib/operations";
import { navigate } from "../lib/router";
import { promptTitle } from "../lib/search";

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
  const trimmed = prompt.trim();
  const autoTitle = promptTitle(trimmed);
  const canSubmit = pending !== null || (trimmed.length >= 3 && ready.length > 0);
  const lockInputs = busy || pending !== null;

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
        subtitle={`Runs on all ${ready.length} ready ${ready.length === 1 ? "video" : "videos"} of ${dataset.name}.`}
      />
      {ready.length === 0 ? (
        <Notice tone="warning" title="No video to search">
          Upload at least one MP4 video to this dataset first. If an upload is still in progress, this page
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
                  {item.name} {item.version ? `· ${item.version}` : ""}
                  {item.available ? "" : " (unavailable)"}
                  {item.default ? " (default)" : ""}
                </option>
              ))}
            </select>
          </div>
          {chosenAdapter === "mock" ? (
            <Notice tone="warning" title="Mock model">
              The mock model does not look at the video: its candidates are placeholders for testing the
              workflow.
            </Notice>
          ) : null}
          {adapterInfo?.requires_gpu ? (
            <Notice>This model runs on the worker’s GPU. A search can take a long time on a laptop.</Notice>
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
            <span className="muted small push-right">Processing can take hours. You can leave and come back.</span>
          </div>
        </form>
      </Frame>
    </div>
  );
}
