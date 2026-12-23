/**
 * Dataset export: one ZIP per dataset (all its searches) built by the worker.
 * Administrators and Dataset Administrators only (enforced by the route guard
 * and by the server): `manifest.json`, `labels.csv`, `openlabel.json`, clips.
 */
import { useEffect, useRef, useState } from "react";

import { ErrorNotice, Frame, Icon, Loading, Notice, PageHeader } from "../components/ui";
import { api, downloadExport, toApiError, type ApiError } from "../lib/api";
import { formatBytes, formatDateTime } from "../lib/format";
import { useApiData, useStatusPolling } from "../lib/hooks";
import { MOCK_ADAPTER_LABEL } from "../lib/mockLabel";
import {
  EXPORT_FORMATS,
  EXPORT_FORMAT_LABEL,
  exportContents,
  exportCreateError,
  exportFormatHint,
  type ExportFormat,
} from "../lib/exportFormats";
import { VERIFIER_NOTE_SHORT, VERIFIER_NOTE_TITLE } from "../lib/verifier";
import type { DatasetExport } from "../types";

const EXPORT_LABEL: Record<DatasetExport["status"], string> = {
  queued: "Queued",
  running: "Building",
  ready: "Ready",
  failed: "Failed",
};

export function ExportPage({ initialDatasetId }: { initialDatasetId: number | null }) {
  const datasets = useApiData((signal) => api.listDatasets(signal), []);
  const [datasetId, setDatasetId] = useState<number | null>(initialDatasetId);
  const [includeUnreviewed, setIncludeUnreviewed] = useState(false);
  // EXP-2 and the 13 Nov client brief: accepted only by default, rejected as negatives on request.
  const [includeRejected, setIncludeRejected] = useState(false);
  const [format, setFormat] = useState<ExportFormat>("openlabel");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (datasetId === null && datasets.data && datasets.data.length > 0) setDatasetId(datasets.data[0].id);
  }, [datasets.data, datasetId]);

  const exports = useApiData(
    (signal) => (datasetId ? api.listExports(datasetId, signal) : Promise.resolve([])),
    [datasetId],
  );
  const building = exports.data?.some((item) => item.status === "queued" || item.status === "running") ?? false;
  useStatusPolling(exports, building, 2500);
  const reload = exports.reload;

  async function create() {
    if (!datasetId) return;
    setBusy(true);
    setError(null);
    try {
      // The list polls while an export is queued or running, so no job loop is needed here.
      await api.createExport(datasetId, includeUnreviewed, format, includeRejected);
    } catch (failure) {
      setError(exportCreateError(toApiError(failure)));
    } finally {
      if (mounted.current) setBusy(false);
      reload();
    }
  }

  async function download(item: DatasetExport) {
    setError(null);
    try {
      await downloadExport(item.id, `dataset-${item.dataset_id}-export-${item.id}.zip`);
    } catch (failure) {
      setError(toApiError(failure));
    }
  }

  async function remove(item: DatasetExport) {
    setError(null);
    try {
      await api.deleteExport(item.id);
    } catch (failure) {
      setError(toApiError(failure));
    } finally {
      reload();
    }
  }

  return (
    <div className="page page--wide">
      <PageHeader
        kicker="Export"
        title="Export dataset"
        subtitle="One ZIP with every search in the dataset: OpenLABEL 1.0.0 bundle (manifest.json, labels.csv, openlabel.json, clips at each final interval), optionally with activitynet.json or thumos.csv."
        back={{ href: "#/", label: "Datasets" }}
      />
      {datasets.error ? <ErrorNotice error={datasets.error} onRetry={datasets.reload} /> : null}
      {datasets.data && datasets.data.length === 0 ? <Notice>There is no dataset to export yet.</Notice> : null}

      {datasets.data && datasets.data.length > 0 ? (
        <div className="export-grid">
          <Frame className="form-frame">
            <div className="stack">
              <div className="stack-sm">
                <span className="label">Dataset</span>
                <div className="radio-list" role="radiogroup" aria-label="Dataset">
                  {datasets.data.map((dataset) => (
                    <button
                      key={dataset.id}
                      type="button"
                      role="radio"
                      aria-checked={datasetId === dataset.id}
                      className={datasetId === dataset.id ? "radio-item is-on" : "radio-item"}
                      onClick={() => {
                        setDatasetId(dataset.id);
                        setError(null);
                      }}
                    >
                      <span className="radio-item__dot" />
                      <span className="radio-item__label">{dataset.name}</span>
                    </button>
                  ))}
                </div>
              </div>
              <div className="stack-sm">
                <span className="label">Export format</span>
                <div className="radio-list" role="radiogroup" aria-label="Export format">
                  {EXPORT_FORMATS.map((option) => (
                    <button
                      key={option.value}
                      type="button"
                      role="radio"
                      aria-checked={format === option.value}
                      className={format === option.value ? "radio-item is-on" : "radio-item"}
                      onClick={() => setFormat(option.value)}
                      title={option.hint}
                    >
                      <span className="radio-item__dot" />
                      <span className="radio-item__label">{option.label}</span>
                    </button>
                  ))}
                </div>
                <p className="muted small">
                  {exportFormatHint(format)}
                </p>
              </div>
              <div className="stack-xs">
                <label className="check small">
                  <input
                    type="checkbox"
                    checked={includeRejected}
                    onChange={(event) => setIncludeRejected(event.target.checked)}
                  />
                  Include rejected candidates as negatives
                </label>
                <label className="check small">
                  <input
                    type="checkbox"
                    checked={includeUnreviewed}
                    onChange={(event) => setIncludeUnreviewed(event.target.checked)}
                  />
                  Include unreviewed candidates
                </label>
              </div>
              <p className="muted small">
                Accepted candidates are always exported, with <code>label_polarity: &quot;positive&quot;</code>.
                Rejected ones are added only when ticked, with <code>&quot;negative&quot;</code> and their clips,
                to be used as negative examples. Unreviewed ones are marked <code>&quot;unreviewed&quot;</code>.
              </p>
              <Notice tone="warning" title="Mock items in exports">
                If a search used the mock adapter, its exported items are labelled{" "}
                <strong>{MOCK_ADAPTER_LABEL}.</strong> No video pixels were analysed for those items;
                timestamps, clips and scores are random synthetic placeholders for workflow testing, not
                real AI detections. Check each item&apos;s <code>provenance.mock</code> flag before use.
              </Notice>
              <div className="verifier-note" role="note" aria-label="Verifier architectural placeholder">
                <Icon name="info" size={16} />
                <div>
                  <strong>{VERIFIER_NOTE_TITLE}</strong>
                  <p>{VERIFIER_NOTE_SHORT}</p>
                </div>
              </div>
              <div className="form-actions">
                <button
                  type="button"
                  className="btn btn-primary btn-lg"
                  disabled={busy || building || !datasetId}
                  onClick={() => void create()}
                >
                  <Icon name="export" />
                  {busy || building ? "Building…" : "Create export"}
                </button>
              </div>
            </div>
          </Frame>

          <section className="stack">
            <h3>Exports</h3>
            {error ? <ErrorNotice error={error} title="Export action failed" /> : null}
            {exports.loading && !exports.data ? <Loading /> : null}
            {exports.error ? <ErrorNotice error={exports.error} onRetry={reload} /> : null}
            {exports.data && exports.data.length === 0 ? <Notice>No export has been created for this dataset.</Notice> : null}
            {exports.data && exports.data.length > 0 ? (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Export</th>
                      <th>Status</th>
                      <th className="right">Items</th>
                      <th className="right">Size</th>
                      <th>Created</th>
                      <th className="right">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {exports.data.map((item) => (
                      <tr key={item.id}>
                        <td className="tabular">
                          #{item.id}
                          <span className="muted small"> · {EXPORT_FORMAT_LABEL[item.format] ?? item.format}</span>
                          {exportContents(item).map((label) => (
                            <span key={label} className="muted small"> · {label}</span>
                          ))}
                        </td>
                        <td>
                          <span className={`chip chip--export-${item.status}`}>
                            {EXPORT_LABEL[item.status]}
                          </span>
                          {item.status === "failed" && item.error_message && (
                            <div className="export-error small">{item.error_message}</div>
                          )}
                        </td>
                        <td className="right tabular">{item.item_count}</td>
                        <td className="right tabular">{formatBytes(item.size_bytes)}</td>
                        <td className="muted small">{formatDateTime(item.created_at)}</td>
                        <td className="right">
                          {item.status === "ready" && item.has_file ? (
                            <button type="button" className="btn btn-ghost btn-sm" onClick={() => void download(item)}>
                              Download
                            </button>
                          ) : null}
                          {item.status !== "running" ? (
                            <button type="button" className="btn btn-ghost btn-sm" onClick={() => void remove(item)}>
                              Delete
                            </button>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </section>
        </div>
      ) : null}
    </div>
  );
}
