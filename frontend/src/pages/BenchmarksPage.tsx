/**
 * Admin-only Benchmarks tab: verified real-model evidence, model-selection audit,
 * prompt A/B examples, long-video stress, the historical full-set reference and
 * the plug-and-play adapter evaluation contract. Evidence is a committed,
 * PII/path-free snapshot so a fresh clone renders the same view; optional local
 * benchmark_kpis runs appear in a separately labelled read-only overlay.
 */
import { ErrorNotice, Frame, Icon, Loading, Notice, PageHeader } from "../components/ui";
import { api } from "../lib/api";
import {
  barWidth,
  chartRuns,
  fmtInterval,
  fmtMemory,
  fmtNumber,
  fmtSeconds,
  fmtSigned,
  iouTone,
  modelDisplayName,
  recallTone,
  runTitle,
} from "../lib/benchmarks";
import { useApiData } from "../lib/hooks";
import type { AdminBenchmarks, BenchmarkRun } from "../types";

function metric(run: BenchmarkRun, key: string): number | null {
  const value = run.metrics?.[key];
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function runtime(run: BenchmarkRun, key: string): number | null {
  const value = run.runtime?.[key];
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function count(value: number | null | undefined) {
  return value != null && Number.isSafeInteger(value) && value >= 0 ? value : "—";
}

function MetricBars({ run, title }: { run: BenchmarkRun; title?: string }) {
  const recall = metric(run, "event_recall_iou03");
  const miou = metric(run, "temporal_miou");
  return (
    <div className="bench-bar" title={title}>
      <div className="bench-bar__head">
        <span>{runTitle(run)}</span>
        <span className="muted small">{run.evidence_scope}</span>
      </div>
      <div className="bench-bar__row">
        <span className="bench-bar__label">R@IoU0.3</span>
        <span className="bench-bar__track" aria-hidden="true">
          <span className={`bench-bar__fill bench-bar__fill--${recallTone(recall)}`} style={{ width: barWidth(recall) }} />
        </span>
        <span className="bench-bar__value tabular">{fmtNumber(recall)}</span>
      </div>
      <div className="bench-bar__row">
        <span className="bench-bar__label">mIoU</span>
        <span className="bench-bar__track" aria-hidden="true">
          <span className={`bench-bar__fill bench-bar__fill--${iouTone(miou)}`} style={{ width: barWidth(miou) }} />
        </span>
        <span className="bench-bar__value tabular">{fmtNumber(miou)}</span>
      </div>
    </div>
  );
}

function BenchmarkTable({ data }: { data: AdminBenchmarks }) {
  return (
    <div className="table-wrap" role="region" aria-label="Results by run" tabIndex={0}>
      <table className="table bench-table" aria-label="Results by run">
        <thead>
          <tr>
            <th>Run</th>
            <th className="right">R@.3</th>
            <th className="right">R@.5</th>
            <th className="right">mIoU</th>
            <th className="right">CCR</th>
            <th className="right">CCR strict</th>
            <th className="right">FP@.3</th>
            <th className="right">Total</th>
            <th className="right">Peak VRAM</th>
          </tr>
        </thead>
        <tbody>
          {data.kpi_runs.map((run) => {
            const fp = metric(run, "false_positives_iou03");
            const peak = runtime(run, "peak_vram_mb");
            const oom = runtime(run, "oom_downgrades");
            return (
              <tr key={run.id}>
                <td>
                  <div className="bench-run">
                    <span className={`bench-dot bench-dot--${/^gemini/i.test(run.model) ? "api" : "gpu"}`} aria-hidden="true" />
                    <div>
                      <div className="bench-run__title">{runTitle(run)}</div>
                      <div className="muted small">
                        {modelDisplayName(run.model)} · {fmtSeconds(run.duration_seconds)}
                      </div>
                    </div>
                  </div>
                </td>
                <td className="right tabular">{fmtNumber(metric(run, "event_recall_iou03"))}</td>
                <td className="right tabular">{fmtNumber(metric(run, "event_recall_iou05"))}</td>
                <td className="right tabular">{fmtNumber(metric(run, "temporal_miou"))}</td>
                <td className="right tabular">{fmtNumber(metric(run, "complete_clip_rate"))}</td>
                <td className="right tabular">{fmtNumber(metric(run, "complete_clip_rate_strict"))}</td>
                <td className="right tabular">{count(fp)}</td>
                <td className="right tabular">{fmtSeconds(runtime(run, "total_processing_seconds"))}</td>
                <td className="right tabular">
                  {/^gemini/i.test(run.model) ? (
                    <span className="muted">N/A · API</span>
                  ) : (
                    <>
                      {fmtMemory(peak)}
                      <span className="muted small"> · OOM {count(oom)}</span>
                    </>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function cancelRetrySummary(run: NonNullable<AdminBenchmarks["long_video_stress"]["cooperative_cancel_restart"]>) {
  // Older runs record a canceled job as "failed". Use the measured video count.
  const count = run.after_cancel.canceled_videos;
  const cancellation = run.cancel_http >= 200 && run.cancel_http < 300 && count > 0
    ? `Processing was canceled for ${count} ${count === 1 ? "video" : "videos"}.`
    : "Cancellation could not be confirmed.";

  if (run.retry_http < 200 || run.retry_http >= 300) return `${cancellation} The retry request failed.`;
  const elapsed = fmtSeconds(run.retry_elapsed_s);
  switch (run.retry_status) {
    case "done": return `${cancellation} The retry completed in ${elapsed}.`;
    case "failed": return `${cancellation} The retry failed after ${elapsed}.`;
    default: return `${cancellation} Retry status: ${run.retry_status}.`;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value != null && typeof value === "object" && !Array.isArray(value);
}

function hasText(value: unknown, ...keys: string[]) {
  return isRecord(value) && keys.every((key) => typeof value[key] === "string");
}

// Fail a malformed refresh before it replaces the last usable snapshot.
function validateSnapshot(b: AdminBenchmarks) {
  const contract = b?.adapter_contract;
  const protocol = contract?.adapter_protocol;
  const entry = contract?.benchmark_entry_point;
  const schema = contract?.kpi_json_schema;
  const records = [
    b?.kpi_runs, b?.local_overlay, b?.model_selection?.candidates, b?.model_selection?.eliminated,
    b?.raw_vs_refined_examples, protocol?.members,
  ];
  const strings = [
    b?.evidence_notes, protocol?.request_fields,
    protocol?.proposal_fields, protocol?.current_adapters, entry?.commands, entry?.flags, entry?.outputs,
    entry?.extension_steps, schema?.required_sections, schema?.config_fields, schema?.aggregate_metrics,
    schema?.runtime_fields, schema?.unit_fields,
  ];
  const stress = b?.long_video_stress;
  const status = stress?.final_status;
  const cancel = stress?.cooperative_cancel_restart;
  const history = b?.historical_reference;
  const selection = b?.model_selection;
  if (b?.schema !== "vlm-admin-benchmarks-v1" || typeof b.generated_at !== "string"
    || (status != null && typeof status !== "string")
    || !hasText(stress, "dataset", "prompt") || !isRecord(stress.engine) || !isRecord(stress.stages)
    || (stress.limitations != null && typeof stress.limitations !== "string")
    || (cancel != null && (!hasText(cancel, "search", "retry_status")
      || !hasText(cancel.after_cancel, "status", "error_message")
      || ![cancel.cancel_http, cancel.retry_http, cancel.after_cancel.canceled_videos].every(Number.isFinite)))
    || !hasText(history, "label", "caveat")
    || ![history.videos, history.cooking?.videos, history.driving?.videos].every(Number.isFinite)
    || !hasText(selection, "primary", "fallback", "audited_at") || !Number.isFinite(selection.listed_model_count)
    || (selection.cost_note != null && typeof selection.cost_note !== "string")
    || !hasText(b, "scope") || !hasText(b.tuning_note, "status", "summary")
    || !hasText(b.sources, "snapshot", "local_overlay")
    || !hasText(b.verifier_architecture, "mvp_consolidation", "extension_hook")
    || !hasText(b.environment, "gpu", "engine_runtime", "app_and_scoring", "cold_load_note", "model")
    || !hasText(contract, "historical_boundary") || !hasText(protocol, "module", "register_in")
    || !hasText(entry, "script", "description") || !hasText(schema, "version", "scoring")
    || records.some((list) => !Array.isArray(list) || !list.every(isRecord))
    || protocol.members.some((item) => !hasText(item, "name", "type", "description"))
    || selection.candidates.some((item) => !hasText(item, "model", "role", "decision")
      || (item.note != null && typeof item.note !== "string"))
    || selection.eliminated.some((item) => !hasText(item, "model", "reason"))
    || b.raw_vs_refined_examples.some((item) => !hasText(item, "video_id", "model", "raw_prompt", "refined_prompt"))
    || strings.some((list) => !Array.isArray(list) || list.some((item) => typeof item !== "string"))
    || new Set(b.kpi_runs.map((run) => run.id)).size !== b.kpi_runs.length
    || new Set(b.local_overlay.map((run) => run.id)).size !== b.local_overlay.length
    || b.kpi_runs.some((run) => !hasText(run, "id", "model", "video", "algorithm_mode", "prompt_mode", "evidence_scope")
      || !isRecord(run.metrics) || !isRecord(run.runtime))
    || b.local_overlay.some((run) => !hasText(run, "id", "model", "dataset"))) {
    throw new Error("The benchmark snapshot is incomplete or has an unsupported format.");
  }
}

export function BenchmarksPage() {
  const data = useApiData(async (signal) => {
    const snapshot = await api.getAdminBenchmarks(signal);
    validateSnapshot(snapshot);
    return snapshot;
  }, []);
  if (data.loading && !data.data) {
    return (
      <div className="page page--wide">
        <Loading label="Loading benchmarks…" />
      </div>
    );
  }
  if (!data.data) {
    return (
      <div className="page page--wide">
        <PageHeader kicker="Administration" title="Model benchmarks" />
        {data.error ? <ErrorNotice error={data.error} onRetry={data.reload} /> : null}
      </div>
    );
  }
  const b = data.data;
  const runCount = b.kpi_runs.length;
  const videos = new Set(b.kpi_runs.map((run) => run.video));
  const primary = b.model_selection;
  const tune = b.tuning_note;
  const long = b.long_video_stress;
  const minutes = fmtNumber(long.video_seconds == null ? null : long.video_seconds / 60, 1);
  const hist = b.historical_reference;
  const historicalDate = hist.label?.match?.(/\b\d{4}-\d{2}-\d{2}\b/)?.[0];
  const contract = b.adapter_contract;
  const contractProtocol = contract.adapter_protocol;
  const entry = contract.benchmark_entry_point;
  const schema = contract.kpi_json_schema;

  return (
    <div className="page page--wide benchmarks">
      <PageHeader
        kicker="Administration"
        title="Model benchmarks"
        subtitle="Compare detection accuracy, processing time and GPU memory use across models."
        actions={
          <div className="row">
            <span className="chip chip--done">
              <Icon name="lock" size={12} /> Admin only
            </span>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => data.reload()}>
              <Icon name="restart" size={14} /> Refresh
            </button>
          </div>
        }
      />

      {data.error ? <ErrorNotice error={data.error} onRetry={data.reload} title="Refresh failed" /> : null}

      <Notice tone="info" title="Scope and limitations">
        Snapshot dated {b.generated_at.slice(0, 10)}. The {minutes}-minute
        video tests processing separately. The snapshot omits the full prediction records, so we cannot verify every query match
        or confirm which inputs produced each cached result.
        {b.local_overlay.length > 0 && " Local results are listed separately."}
      </Notice>

      <section className="bench-kpis" aria-label="Benchmark highlights">
        <Frame className="bench-kpi">
          <span className="label">Benchmark runs</span>
          <strong className="bench-kpi__value">{runCount}</strong>
          <span className="muted small">{runCount ? `Across ${videos.size} clips` : "No benchmark runs available"}</span>
        </Frame>
        <Frame className="bench-kpi">
          <span className="label">Gemini models</span>
          <strong className="bench-kpi__value">{primary.listed_model_count} listed</strong>
          <span className="muted small">
            {primary.candidates.length} compared · Primary <code>{primary.primary}</code> · fallback <code>{primary.fallback}</code>
          </span>
        </Frame>
        <Frame className="bench-kpi">
          <span className="label">Peak GPU memory</span>
          <strong className="bench-kpi__value">{fmtMemory(long.engine.peak_vram_mb)}</strong>
          <span className="muted small">Memory downgrades {count(long.engine.oom_downgrades)} · Failed windows {count(long.engine.permanent_failed_windows)}</span>
        </Frame>
        <Frame className="bench-kpi">
          <span className="label">Processing time</span>
          <strong className="bench-kpi__value">{fmtSeconds(long.job_elapsed_s)}</strong>
          <span className="muted small">
            {minutes} min video · {fmtSeconds(long.queue_wait_s)} in queue · <strong>{long.final_status ?? "—"}</strong>
          </span>
        </Frame>
      </section>

      <section className="stack" aria-labelledby="bench-table-heading">
        <div className="section-title">
          <div>
            <h3 id="bench-table-heading">Results by run</h3>
            <p className="muted small">
              R@.3 and R@.5 measure recall at overlap thresholds of 0.3 and 0.5. mIoU is mean intersection over union. CCR is complete clip rate
              (2 s tolerance, zero for strict CCR). FP@.3 counts false positives. A dash means unavailable. Local GPU metrics do not apply to Gemini.
            </p>
          </div>
        </div>
        <BenchmarkTable data={b} />
      </section>

      <section className="stack" aria-labelledby="bench-chart-heading">
        <div className="section-title">
          <div>
            <h3 id="bench-chart-heading">Recall and mIoU at a glance</h3>
            <p className="muted small">Values are rounded to three decimal places.</p>
          </div>
        </div>
        <div className="bench-bars-grid">
          {chartRuns(b.kpi_runs).map((run) => (
            <MetricBars key={run.id} run={run} />
          ))}
        </div>
      </section>

      <section className="stack" aria-labelledby="bench-tuning-heading">
        <div className="section-title">
          <h3 id="bench-tuning-heading">Baseline and improved configurations</h3>
        </div>
        <Notice tone="warning" title={tune.status === "open for review" ? "No final choice yet" : tune.status}>
          {tune.summary}
        </Notice>
      </section>

      <div className="bench-two-col">
        <section className="stack" aria-labelledby="bench-models-heading">
          <div className="section-title">
            <h3 id="bench-models-heading">Gemini model comparison</h3>
            <span className="muted small">listed {primary.listed_model_count} · {primary.audited_at}</span>
          </div>
          <div className="table-wrap" role="region" aria-label="Gemini models" tabIndex={0}>
            <table className="table" aria-label="Gemini model comparison">
              <thead>
                <tr>
                  <th>Candidate</th>
                  <th>Role / decision</th>
                  <th className="right">Refine</th>
                  <th className="right">Detect</th>
                  <th className="right">R@.3 / mIoU</th>
                  <th className="right">FP</th>
                </tr>
              </thead>
              <tbody>
                {primary.candidates.map((candidate) => (
                  <tr key={candidate.model}>
                    <td>
                      <code>{candidate.model}</code>
                      {candidate.note ? <div className="muted small">{candidate.note}</div> : null}
                    </td>
                    <td>
                      <strong>{candidate.role}</strong>
                      <div className="muted small">{candidate.decision}</div>
                    </td>
                    <td className="right tabular">
                      {candidate.refine_success == null ? "—" : `${candidate.refine_success}/${count(candidate.refine_attempts)}`}
                      {Number.isFinite(candidate.refine_median_latency_s) ? (
                        <div className="muted small">{fmtNumber(candidate.refine_median_latency_s, 2)} s med.</div>
                      ) : null}
                    </td>
                    <td className="right tabular">
                      {candidate.detect_success == null ? "—" : `${candidate.detect_success}/${count(candidate.detect_attempts)}`}
                      {Number.isFinite(candidate.detect_median_latency_s) ? (
                        <div className="muted small">{fmtNumber(candidate.detect_median_latency_s, 2)} s med.</div>
                      ) : null}
                    </td>
                    <td className="right tabular">
                      {fmtNumber(candidate.detect_recall_iou03)} / {fmtNumber(candidate.detect_mean_temporal_iou)}
                    </td>
                    <td className="right tabular">{count(candidate.detect_false_positives)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="bench-eliminated">
            <span className="label">Excluded models</span>
            <ul>
              {primary.eliminated.map((item) => (
                <li key={item.model}>
                  <code>{item.model}</code> — {item.reason}
                </li>
              ))}
            </ul>
            {primary.cost_note ? <p className="muted small">{primary.cost_note}</p> : null}
          </div>
        </section>

        <section className="stack" aria-labelledby="bench-history-heading">
          <div className="section-title">
            <h3 id="bench-history-heading">Earlier evaluation</h3>
            <span className="chip chip--partial">Archived</span>
          </div>
          <Notice tone="warning" title="For reference only">
            The {hist.videos}-video held-out evaluation{historicalDate && ` from ${historicalDate}`} was not repeated.
            It used a different sample and hardware, so its results cannot be compared with the ones above.
          </Notice>
          <div className="table-wrap" role="region" aria-label="Historical results" tabIndex={0}>
            <table className="table bench-history" aria-label="Earlier evaluation results">
              <thead>
                <tr>
                  <th>Set</th>
                  <th className="right">Videos</th>
                  <th className="right">Coverage</th>
                  <th className="right">R@IoU.3</th>
                  <th className="right">CCR</th>
                  <th className="right">Review load</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Cooking</td>
                  <td className="right tabular">{hist.cooking.videos}</td>
                  <td className="right tabular">{fmtNumber(hist.cooking.coverage)}</td>
                  <td className="right tabular">{fmtNumber(hist.cooking.iou_recall_03)}</td>
                  <td className="right tabular">{fmtNumber(hist.cooking.ccr, 2)}</td>
                  <td className="right tabular">{fmtNumber(hist.cooking.review_load)}</td>
                </tr>
                <tr>
                  <td>Driving</td>
                  <td className="right tabular">{hist.driving.videos}</td>
                  <td className="right tabular">{fmtNumber(hist.driving.coverage)}</td>
                  <td className="right tabular">{fmtNumber(hist.driving.iou_recall_03)}</td>
                  <td className="right tabular">{fmtNumber(hist.driving.ccr, 2)}</td>
                  <td className="right tabular">{fmtNumber(hist.driving.review_load)}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="muted small">{hist.caveat}</p>
        </section>
      </div>

      <section className="stack" aria-labelledby="bench-refine-heading">
        <div className="section-title">
          <div>
            <h3 id="bench-refine-heading">Raw vs auto-refined prompt</h3>
            <p className="muted small">
              {b.raw_vs_refined_examples.length} pairs from the sample. Compare overlap before and after refinement for each clip.
            </p>
          </div>
        </div>
        <div className="bench-examples">
          {b.raw_vs_refined_examples.map((example, index) => (
            <Frame key={`${example.video_id}-${example.model}-${index}`} className="bench-example">
              <div className="row-between">
                <div>
                  <div className="kicker">{example.video_id}</div>
                  <strong>{example.model}</strong>
                </div>
                <span className={`chip ${example.iou_delta >= 0.05 ? "chip--done" : example.iou_delta <= -0.05 ? "chip--failed" : "chip--empty"}`}>
                  ΔIoU {fmtSigned(example.iou_delta)}
                </span>
              </div>
              <p className="muted small">Reference {fmtInterval(example.gt_interval_s)}</p>
              <div className="bench-example__pair">
                <div>
                  <span className="label">Raw prompt → prediction</span>
                  <p className="small">{example.raw_prompt}</p>
                  <div className="tabular">
                    {fmtInterval(example.raw_prediction_s)} · IoU {fmtNumber(example.raw_iou)} · R@.3 {fmtNumber(example.raw_recall_iou03)}
                  </div>
                </div>
                <div>
                  <span className="label">Auto-refined → prediction</span>
                  <p className="small">{example.refined_prompt}</p>
                  <div className="tabular">
                    {fmtInterval(example.refined_prediction_s)} · IoU {fmtNumber(example.refined_iou)} · R@.3 {fmtNumber(example.refined_recall_iou03)}
                  </div>
                </div>
              </div>
            </Frame>
          ))}
        </div>
      </section>

      <section className="stack" aria-labelledby="bench-long-heading">
        <div className="section-title">
          <div>
            <h3 id="bench-long-heading">Long-video processing test</h3>
            <p className="muted small">
              {long.dataset} · {fmtSeconds(long.video_seconds)} · single prompt “{long.prompt}” · Reference {fmtInterval(long.gt_interval_s)}
            </p>
          </div>
          <span className="chip">Status · {long.final_status ?? "—"}</span>
        </div>
        <div className="bench-stages">
          {Object.entries(long.stages).map(([name, stage]) => (
            <div key={name} className="bench-stage">
              <span className="label">{name.charAt(0).toUpperCase() + name.slice(1)}</span>
              <strong className="tabular">{fmtSeconds(stage?.seconds)}</strong>
              <span className="muted small">
                {stage?.total != null ? `${count(stage.processed)}/${count(stage.total)} windows` : stage?.processed != null ? `${count(stage.processed)} processed` : null}
              </span>
            </div>
          ))}
        </div>
        <div className="bench-two-col">
          <Frame className="bench-note">
            <h4>Processing details</h4>
            <ul className="bench-list">
              <li>
                Job elapsed <strong>{fmtSeconds(long.job_elapsed_s)}</strong> after <strong>{fmtSeconds(long.queue_wait_s)}</strong> queue
                wait; peak VRAM <strong>{fmtMemory(long.engine.peak_vram_mb)}</strong>; OOM downgrades{" "}
                <strong>{count(long.engine.oom_downgrades)}</strong>; failed attempts <strong>{count(long.engine.failed_attempts)}</strong>.
              </li>
              <li>
                Engine windows: {long.engine.window_counts ? Object.entries(long.engine.window_counts).map(([k, v]) => `${k} = ${v}`).join(", ") : "—"}
                {" · "}inference total <strong>{long.engine.inference_ms_total == null ? "—" : fmtSeconds(long.engine.inference_ms_total / 1000)}</strong>.
              </li>
              <li>
                {long.candidates
                  ? `Best candidate IoU ${fmtNumber(long.candidates.best_iou)} (R@.3 ${fmtNumber(long.candidates.recall_iou03)}, R@.5 ${fmtNumber(long.candidates.recall_iou05)}); predicted ${count(long.candidates.predicted_events)} intervals with ${count(long.candidates.false_positives_iou03)} false positives at IoU≥0.3; coverage ${fmtNumber(long.candidates.coverage)}; review load ${fmtNumber(long.candidates.review_load)}.`
                  : "Candidate evaluation unavailable."}
              </li>
              {long.cooperative_cancel_restart?.after_cancel ? (
                <li>
                  Cancel and retry test ({long.cooperative_cancel_restart.search}): {cancelRetrySummary(long.cooperative_cancel_restart)}
                </li>
              ) : null}
              <li className="muted">{long.limitations}</li>
            </ul>
          </Frame>
          <Frame className="bench-note">
            <h4>Environment and startup time</h4>
            <dl className="bench-dl">
              <dt>GPU</dt>
              <dd>{b.environment.gpu}</dd>
              <dt>Engine</dt>
              <dd>{b.environment.engine_runtime}</dd>
              <dt>Scoring</dt>
              <dd>{b.environment.app_and_scoring}</dd>
              <dt>Cold load</dt>
              <dd>{b.environment.cold_load_note}</dd>
              <dt>Models</dt>
              <dd>{b.environment.model}</dd>
            </dl>
          </Frame>
        </div>
      </section>

      <section className="stack" aria-labelledby="bench-contract-heading">
        <div className="section-title">
          <div>
            <h3 id="bench-contract-heading">Adapter evaluation requirements</h3>
            <p className="muted small">
              Each model uses the same scoring format. For integration instructions, see{" "}
              <code>docs/BENCHMARK_ADAPTER_CONTRACT.md</code>.
            </p>
          </div>
          <span className="chip chip--done">
            <Icon name="chart" size={13} /> Contract
          </span>
        </div>
        <div className="bench-contract-grid">
          <Frame className="bench-note">
            <h4>1 · Adapter interface</h4>
            <p className="small">
              <code>{contractProtocol.module}</code>
            </p>
            <div className="table-wrap" role="region" aria-label="Adapter members" tabIndex={0}>
              <table className="table bench-compact" aria-label="Adapter interface members">
                <thead>
                  <tr>
                    <th>Member</th>
                    <th>Type</th>
                    <th>Purpose</th>
                  </tr>
                </thead>
                <tbody>
                  {contractProtocol.members.map((member) => (
                    <tr key={member.name}>
                      <td>
                        <code>{member.name}</code>
                      </td>
                      <td>
                        <code>{member.type}</code>
                      </td>
                      <td>{member.description}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted small">
              Request: <code>{contractProtocol.request_fields.join(", ")}</code>
            </p>
            <p className="muted small">
              Proposal: <code>{contractProtocol.proposal_fields.join(", ")}</code>
            </p>
            <p className="muted small">
              Current adapters: {contractProtocol.current_adapters.join(" · ")}. Register in{" "}
              <code>{contractProtocol.register_in}</code>.
            </p>
          </Frame>

          <Frame className="bench-note">
            <h4>2 · CLI entry point: <code>{entry.script}</code></h4>
            <p className="small">{entry.description}</p>
            <pre className="bench-code" tabIndex={0} aria-label="Benchmark CLI commands">
              {entry.commands.join("\n")}
            </pre>
            <p className="muted small">
              Flags: <code>{entry.flags.join(" ")}</code>
            </p>
            <p className="muted small">Outputs: {entry.outputs.join(" · ")}</p>
            <ol className="bench-steps">
              {entry.extension_steps.map((step) => (
                <li key={step}>{step}</li>
              ))}
            </ol>
            <p className="muted small">{contract.historical_boundary}</p>
          </Frame>
        </div>
        <Frame className="bench-note">
          <h4>3 · KPI JSON schema — <code>{schema.version}</code></h4>
          <div className="bench-schema">
            <div>
              <span className="label">Required sections</span>
              <p className="small"><code>{schema.required_sections.join(" · ")}</code></p>
            </div>
            <div>
              <span className="label">Config fields</span>
              <p className="small"><code>{schema.config_fields.join(" · ")}</code></p>
            </div>
            <div>
              <span className="label">Aggregate metrics</span>
              <p className="small"><code>{schema.aggregate_metrics.join(" · ")}</code></p>
            </div>
            <div>
              <span className="label">Runtime fields</span>
              <p className="small"><code>{schema.runtime_fields.join(" · ")}</code></p>
            </div>
            <div>
              <span className="label">Per-unit fields</span>
              <p className="small"><code>{schema.unit_fields.join(" · ")}</code></p>
            </div>
            <div>
              <span className="label">Scoring</span>
              <p className="small">{schema.scoring}</p>
            </div>
          </div>
        </Frame>
      </section>

      {b.local_overlay.length > 0 ? (
        <section className="stack" aria-labelledby="bench-local-heading">
          <div className="section-title">
            <div>
              <h3 id="bench-local-heading">Local benchmark runs</h3>
              <p className="muted small">
                These local results are separate from the published snapshot.
              </p>
            </div>
            <span className="chip chip--partial">{b.local_overlay.length} local</span>
          </div>
          <div className="table-wrap" role="region" aria-label="Local results" tabIndex={0}>
            <table className="table" aria-label="Local benchmark overlay">
              <thead>
                <tr>
                  <th>Run id</th>
                  <th>Model</th>
                  <th>Dataset</th>
                  <th className="right">Units</th>
                  <th className="right">R@.3</th>
                  <th className="right">mIoU</th>
                  <th className="right">Total</th>
                </tr>
              </thead>
              <tbody>
                {b.local_overlay.map((run) => (
                  <tr key={run.id}>
                    <td><code>{run.id}</code></td>
                    <td>{run.model}</td>
                    <td>{run.dataset}</td>
                    <td className="right tabular">{count(run.n_units)}</td>
                    <td className="right tabular">{fmtNumber(run.event_recall_iou03)}</td>
                    <td className="right tabular">{fmtNumber(run.temporal_miou)}</td>
                    <td className="right tabular">{fmtSeconds(run.total_processing_seconds)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      <Frame className="bench-note bench-governance">
        <details>
          <summary>Methodology and sources</summary>
          <p>{b.scope}</p>
          <p>{hist.label}</p>
          <ul className="bench-list">
            {b.evidence_notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
            <li>{b.verifier_architecture.mvp_consolidation}</li>
            <li className="muted">{b.verifier_architecture.extension_hook}</li>
          </ul>
          <p className="muted small">
            Source snapshot <code>{b.sources.snapshot}</code> · local results <code>{b.sources.local_overlay}</code>.
          </p>
        </details>
      </Frame>
    </div>
  );
}
