import { useState } from "react";

import { Dialog, EmptyState, ErrorNotice, Frame, Icon, PageHeader, ProgressBar } from "../components/ui";
import { api, toApiError, type ApiError } from "../lib/api";
import { matchesDatasetQuery } from "../lib/datasets";
import { formatDate, percent } from "../lib/format";
import { useApiData } from "../lib/hooks";
import { loadHistory } from "../lib/operations";
import { navigate } from "../lib/router";
import { useSession } from "../lib/session";
import type { Dataset } from "../types";

interface DatasetCardData {
  dataset: Dataset;
  videos: number;
  searches: number;
  reviewed: number;
  total: number;
}

async function loadCards(signal: AbortSignal): Promise<DatasetCardData[]> {
  const datasets = await api.listDatasets(signal);
  return Promise.all(datasets.map(async dataset => {
    const [videos, searches] = await Promise.all([api.listVideos(dataset.id, signal), loadHistory(dataset.id, signal)]);
    return {
      dataset, videos: videos.length, searches: searches.length,
      reviewed: searches.reduce((sum, item) => sum + item.reviewed, 0),
      total: searches.reduce((sum, item) => sum + item.total, 0),
    };
  }));
}

function DatasetCard({ data }: { data: DatasetCardData }) {
  const { dataset, videos, searches, total, reviewed } = data;
  return (
    <a className="blueprint dataset-card" href={`#/workspace/datasets/${dataset.id}`}>
      <i className="corner tl" />
      <i className="corner tr" />
      <i className="corner bl" />
      <i className="corner br" />
      <div className="dataset-card__head">
        <span className="muted small">Created {formatDate(dataset.created_at)}</span>
        <span className="dataset-card__name">{dataset.name}</span>
      </div>
      <div className="dataset-card__stats">
        <div>
          <span className="figure">{videos}</span>
          <span className="muted small">Videos</span>
        </div>
        <div>
          <span className="figure">{searches}</span>
          <span className="muted small">Searches</span>
        </div>
      </div>
      <div className="dataset-card__progress">
        <div className="row-between small">
          <span className="muted">Review progress</span>
          <span className="tabular">{total ? `${reviewed} / ${total} · ${percent(reviewed / total)}` : "No candidates yet"}</span>
        </div>
        <ProgressBar value={total ? reviewed / total : 0} label={`Review progress of ${dataset.name}`} />
      </div>
    </a>
  );
}

function NewDatasetDialog({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function create() {
    // Enter in the name field submits the form even while the Create button is disabled.
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const dataset = await api.createDataset(name.trim());
      navigate(`/workspace/datasets/${dataset.id}`);
    } catch (failure) {
      setError(toApiError(failure));
      setBusy(false);
    }
  }

  return (
    <Dialog
      title="New dataset"
      onClose={onClose}
      busy={busy}
      actions={
        <>
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!name.trim() || busy}
            onClick={() => void create()}
          >
            {busy ? "Creating…" : "Create dataset"}
          </button>
        </>
      }
    >
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (name.trim()) void create();
        }}
      >
        <div className="field">
          <label htmlFor="dataset-name">Name</label>
          <input
            id="dataset-name"
            className="input"
            value={name}
            maxLength={200}
            onChange={(event) => setName(event.target.value)}
            placeholder="e.g. Warehouse operations"
          />
        </div>
        <div className="muted small">Name it after its use case. You can upload videos after the dataset is created.</div>
        {error ? <ErrorNotice error={error} title="Could not create the dataset" /> : null}
      </form>
    </Dialog>
  );
}

export function DatasetsPage() {
  const session = useSession();
  const cards = useApiData((signal) => loadCards(signal), []);
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState("");

  const count = cards.data?.length ?? 0;
  const shown = cards.data?.filter((data) => matchesDatasetQuery(data.dataset.name, query)) ?? [];
  const filtering = query.trim() !== "";
  const subtitle = cards.data
    ? `${count} ${count === 1 ? "dataset" : "datasets"}${session.canManage ? "" : " assigned to you"}`
    : "Loading datasets…";

  return (
    <div className="page">
      <PageHeader
        kicker="Workspace"
        title="Datasets"
        subtitle={subtitle}
        actions={
          session.canManage ? (
            <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
              <Icon name="plus" />
              New dataset
            </button>
          ) : null
        }
      />

      {cards.error ? <ErrorNotice error={cards.error} onRetry={cards.reload} /> : null}

      {cards.loading && !cards.data ? (
        <div className="card-grid">
          {[0, 1, 2].map((index) => (
            <Frame key={index} className="dataset-card skeleton">
              <div className="skeleton__line w30" />
              <div className="skeleton__line w70 tall" />
              <div className="skeleton__block" />
            </Frame>
          ))}
        </div>
      ) : null}

      {cards.data && cards.data.length > 0 ? (
        <div className="row dataset-search" role="search">
          <label htmlFor="dataset-search" className="sr-only">Search datasets by name</label>
          <input
            id="dataset-search"
            type="search"
            className="input"
            value={query}
            maxLength={200}
            placeholder="Search datasets by name"
            onChange={(event) => setQuery(event.target.value)}
          />
          {filtering ? (
            <span className="muted small" role="status">
              {shown.length} of {count} {count === 1 ? "dataset" : "datasets"}
            </span>
          ) : null}
        </div>
      ) : null}

      {shown.length > 0 ? (
        <div className="card-grid">
          {shown.map((data) => (
            <DatasetCard key={data.dataset.id} data={data} />
          ))}
        </div>
      ) : null}

      {cards.data && cards.data.length > 0 && shown.length === 0 ? (
        <Frame className="empty-frame">
          <EmptyState title="No dataset matches this search">
            No dataset name contains “{query.trim()}”.{" "}
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => setQuery("")}>
              Clear search
            </button>
          </EmptyState>
        </Frame>
      ) : null}

      {cards.data && cards.data.length === 0 ? (
        <Frame className="empty-frame">
          <EmptyState title={session.canManage ? "No datasets yet" : "No datasets assigned to you yet"}>
            {session.canManage
              ? "Create a dataset, upload MP4 videos, then run a search."
              : "When an administrator assigns you to a dataset, it will appear here."}
          </EmptyState>
        </Frame>
      ) : null}

      {creating ? <NewDatasetDialog onClose={() => setCreating(false)} /> : null}
    </div>
  );
}
