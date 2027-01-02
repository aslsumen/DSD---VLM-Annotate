import { useState } from "react";

import { Dialog, EmptyState, ErrorNotice, Frame, Icon, PageHeader, ProgressBar } from "../components/ui";
import { api, toApiError, type ApiError } from "../lib/api";
import { matchesDatasetQuery } from "../lib/datasets";
import { formatDate, percent } from "../lib/format";
import { useApiData } from "../lib/hooks";
import { navigate } from "../lib/router";
import { useSession } from "../lib/session";
import type { Dataset, DatasetStats } from "../types";

function DatasetCard({ dataset, stats }: { dataset: Dataset; stats?: DatasetStats }) {
  const { videos, searches, total = 0, reviewed = 0 } = stats ?? {};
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
          <span className="figure">{videos ?? "—"}</span>
          <span className="muted small">Videos</span>
        </div>
        <div>
          <span className="figure">{searches ?? "—"}</span>
          <span className="muted small">Searches</span>
        </div>
      </div>
      <div className="dataset-card__progress">
        <div className="row-between small">
          <span className="muted">Review progress</span>
          <span className="tabular">{total ? `${reviewed} / ${total} · ${percent(reviewed / total)}` : stats ? "No candidates yet" : "—"}</span>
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
  const cards = useApiData(api.listDatasets, []);
  // Names are searchable immediately. A single scoped request fills in all cards.
  const stats = useApiData(async (signal) => {
    if (!cards.data?.length) return null;
    const rows = await api.datasetStats(signal);
    return new Map(rows.map(row => [row.deletion_etag, row]));
  }, [cards.data?.length]);
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState("");

  // A dataset may disappear between the two reads. Never attach a replacement's
  // statistics to a card with the same numeric ID.
  const available = cards.data?.filter(dataset => !stats.data || stats.data.has(dataset.deletion_etag)) ?? [];
  const count = available.length;
  const shown = available.filter(dataset => matchesDatasetQuery(dataset.name, query));
  const filtering = query.trim() !== "";
  const subtitle = cards.data
    ? `${count} ${count === 1 ? "dataset" : "datasets"}${session.canManage ? "" : " assigned to you"}`
    : cards.error ? undefined : "Loading datasets…";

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

      {stats.error ? <ErrorNotice error={stats.error} title="Could not load dataset statistics" onRetry={stats.reload} /> : null}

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

      {count > 0 ? (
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
          {shown.map((dataset) => (
            <DatasetCard key={dataset.id} dataset={dataset} stats={stats.data?.get(dataset.deletion_etag)} />
          ))}
        </div>
      ) : null}

      {count > 0 && shown.length === 0 ? (
        <Frame className="empty-frame">
          <EmptyState title="No dataset matches this search">
            No dataset name contains “{query.trim()}”.{" "}
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => setQuery("")}>
              Clear search
            </button>
          </EmptyState>
        </Frame>
      ) : null}

      {cards.data && count === 0 ? (
        <Frame className="empty-frame">
          <EmptyState title={session.canManage ? "No datasets yet" : "No datasets assigned to you yet"}>
            {session.canManage
              ? "Create a dataset, upload videos, then run a search."
              : "When an Administrator or Dataset Administrator adds you to a dataset, it will appear here."}
          </EmptyState>
        </Frame>
      ) : null}

      {creating ? <NewDatasetDialog onClose={() => setCreating(false)} /> : null}
    </div>
  );
}
