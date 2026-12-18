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
  const value = run.metrics[key];
  return typeof value === "number" ? value : null;
}

function runtime(run: BenchmarkRun, key: string): number | null {
  const value = run.runtime[key];
  return typeof value === "number" ? value : null;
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
    <div className="table-wrap">
      <table className="table bench-table" aria-label="Verified real-model KPI runs">
        <thead>
          <tr>
            <th>Real run</th>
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
                    <span className={`bench-dot bench-dot--${run.model === "VideoJev-4B" ? "gpu" : "api"}`} aria-hidden="true" />
                    <div>
                      <div className="bench-run__title">{runTitle(run)}</div>
                      <div className="muted small">
                        {modelDisplayName(run.model)} · {run.duration_seconds.toFixed(0)} s · {run.evidence_scope}
                      </div>
                    </div>
                  </div>
                </td>
                <td className="right tabular">{fmtNumber(metric(run, "event_recall_iou03"))}</td>
                <td className="right tabular">{fmtNumber(metric(run, "event_recall_iou05"))}</td>
                <td className="right tabular">{fmtNumber(metric(run, "temporal_miou"))}</td>
                <td className="right tabular">{fmtNumber(metric(run, "complete_clip_rate"))}</td>
                <td className="right tabular">{fmtNumber(metric(run, "complete_clip_rate_strict"))}</td>
                <td className="right tabular">{fp === null ? "—" : fp}</td>
                <td className="right tabular">{fmtSeconds(runtime(run, "total_processing_seconds"))}</td>
                <td className="right tabular">
                  {peak === null ? (
                    <span className="muted">n/a · API</span>
                  ) : (
                    <>
                      {peak.toFixed(1)} MB
                      <span className="muted small"> · OOM {oom ?? 0}</span>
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

export function BenchmarksPage() {
  const data = useApiData((signal) => api.getAdminBenchmarks(signal), []);
  if (data.loading && !data.data) {
    return (
      <div className="page page--wide">
        <Loading label="Loading benchmark evidence…" />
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
  const realRuns = b.kpi_runs.length;
  const primary = b.model_selection;
  const tune = b.tuning_note;
  const long = b.long_video_stress;
  const hist = b.historical_reference;
  const contract = b.adapter_contract;
  const contractProtocol = contract.adapter_protocol;
  const entry = contract.benchmark_entry_point;
  const schema = contract.kpi_json_schema;

  return (
    <div className="page page--wide benchmarks">
      <PageHeader
        kicker="Administration"
        title="Model benchmarks"
        subtitle="Verified real-model KPIs, honest tuning boundary and the plug-and-play evaluation contract — Administrator only."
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

      <Notice tone="info" title="Evidence boundary — read before quoting numbers">
        {b.scope} External {b.generated_at.slice(0, 10)} snapshot · {realRuns} real runs · no mock detections.{" "}
        {b.sources.local_overlay_count > 0
          ? `${b.sources.local_overlay_count} local overlay run${b.sources.local_overlay_count === 1 ? "" : "s"} listed separately below.`
          : "No local benchmark overlay in this clone; committed snapshot only."}
      </Notice>

      <section className="bench-kpis" aria-label="Benchmark highlights">
        <Frame className="bench-kpi">
          <span className="label">Verified real runs</span>
          <strong className="bench-kpi__value">{realRuns}</strong>
          <span className="muted small">Session-2 matched samples: 40 s demo, 20 s cooking, 30 s driving</span>
        </Frame>
        <Frame className="bench-kpi">
          <span className="label">Audited Gemini candidates</span>
          <strong className="bench-kpi__value">{primary.listed_model_count} listed</strong>
          <span className="muted small">
            Primary <code>{primary.primary}</code> · fallback <code>{primary.fallback}</code>
          </span>
        </Frame>
        <Frame className="bench-kpi">
          <span className="label">Real GPU headroom</span>
          <strong className="bench-kpi__value">{long.engine.peak_vram_mb?.toFixed(0) ?? "—"} MB</strong>
          <span className="muted small">Peak VRAM · 0 OOM downgrades · 0 failed windows · RTX 4060 8 GB</span>
        </Frame>
        <Frame className="bench-kpi">
          <span className="label">Long 10-min real API+worker</span>
          <strong className="bench-kpi__value">{long.job_elapsed_s.toFixed(1)} s</strong>
          <span className="muted small">
            job elapsed (+{long.queue_wait_s.toFixed(1)} s queue) · status <strong>{long.final_status}</strong>
          </span>
        </Frame>
      </section>

      <section className="stack" aria-labelledby="bench-table-heading">
        <div className="section-title">
          <div>
            <h3 id="bench-table-heading">Verified real-model KPI runs</h3>
            <p className="muted small">
              Real VideoJev-4B GPU runs and live Gemini calls. R@.3/.5 = Event Recall at IoU; CCR = Complete Clip Rate
              (2 s tolerance); FP@.3 = false positives. Gemini has no local load, VRAM or OOM readout.
            </p>
          </div>
        </div>
        <BenchmarkTable data={b} />
      </section>

      <section className="stack" aria-labelledby="bench-chart-heading">
        <div className="section-title">
          <div>
            <h3 id="bench-chart-heading">Recall and mIoU at a glance</h3>
            <p className="muted small">Bars are drawn from the same KPI fields and always print the exact number beside them.</p>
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
          <h3 id="bench-tuning-heading">Baseline vs improved — open tuning decision</h3>
        </div>
        <Notice tone="warning" title={tune.status}>
          {tune.summary}
        </Notice>
      </section>

      <div className="bench-two-col">
        <section className="stack" aria-labelledby="bench-models-heading">
          <div className="section-title">
            <h3 id="bench-models-heading">Live Gemini model audit</h3>
            <span className="muted small">listed {primary.listed_model_count} · {primary.audited_at}</span>
          </div>
          <div className="table-wrap">
            <table className="table" aria-label="Gemini model audit">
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
                      {candidate.refine_success === null ? "—" : `${candidate.refine_success}/${candidate.refine_attempts}`}
                      {candidate.refine_median_latency_s !== null ? (
                        <div className="muted small">{candidate.refine_median_latency_s.toFixed(2)} s med.</div>
                      ) : null}
                    </td>
                    <td className="right tabular">
                      {candidate.detect_success === null ? "—" : `${candidate.detect_success}/${candidate.detect_attempts}`}
                      {candidate.detect_median_latency_s !== null ? (
                        <div className="muted small">{candidate.detect_median_latency_s.toFixed(1)} s med.</div>
                      ) : null}
                    </td>
                    <td className="right tabular">
                      {fmtNumber(candidate.detect_recall_iou03)} / {fmtNumber(candidate.detect_mean_temporal_iou)}
                    </td>
                    <td className="right tabular">{candidate.detect_false_positives ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="bench-eliminated">
            <span className="label">Eliminated during audit</span>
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
            <h3 id="bench-history-heading">Historical reference only</h3>
            <span className="chip chip--partial">Not regenerated</span>
          </div>
          <Notice tone="warning" title={hist.label}>
            Prior 53-video held-out run for context; it is not part of this Session-2/3 matched sample.
          </Notice>
          <div className="table-wrap">
            <table className="table" aria-label="Historical full-set reference">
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
                  <td className="right tabular">{fmtNumber(hist.cooking.ccr)}</td>
                  <td className="right tabular">{fmtNumber(hist.cooking.review_load)}</td>
                </tr>
                <tr>
                  <td>Driving</td>
                  <td className="right tabular">{hist.driving.videos}</td>
                  <td className="right tabular">{fmtNumber(hist.driving.coverage)}</td>
                  <td className="right tabular">{fmtNumber(hist.driving.iou_recall_03)}</td>
                  <td className="right tabular">{fmtNumber(hist.driving.ccr)}</td>
                  <td className="right tabular">{fmtNumber(hist.driving.review_load)}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="muted small">{hist.caveat}</p>
          <p className="muted small">
            Environment: {b.environment.gpu}; engine {b.environment.engine_runtime}; app/scoring {b.environment.app_and_scoring}.
          </p>
        </section>
      </div>

      <section className="stack" aria-labelledby="bench-refine-heading">
        <div className="section-title">
          <div>
            <h3 id="bench-refine-heading">Raw vs auto-refined prompt — real A/B examples</h3>
            <p className="muted small">
              {b.raw_vs_refined_examples.length} real pairs from the matched sample. Refinement helps demo Gemini
              strongly, is neutral on VideoJev boundaries and mixed on clips; it is not claimed universally helpful.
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
              <p className="muted small">GT {fmtInterval(example.gt_interval_s)}</p>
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
            <h3 id="bench-long-heading">Long-video real API + worker stress</h3>
            <p className="muted small">
              {long.dataset} · {long.video_seconds.toFixed(0)} s · single prompt “{long.prompt}” · GT {fmtInterval(long.gt_interval_s)}
            </p>
          </div>
          <span className="chip chip--done">Search done · real GPU</span>
        </div>
        <div className="bench-stages">
          {Object.entries(long.stages).map(([name, stage]) => (
            <div key={name} className="bench-stage">
              <span className="label">{name}</span>
              <strong className="tabular">{stage.seconds === null ? "—" : `${stage.seconds.toFixed(1)} s`}</strong>
              <span className="muted small">
                {stage.total !== null ? `${stage.processed}/${stage.total} windows` : stage.processed !== null ? `${stage.processed} processed` : "stage"}
              </span>
            </div>
          ))}
        </div>
        <div className="bench-two-col">
          <Frame className="bench-note">
            <h4>Measured real behaviour</h4>
            <ul className="bench-list">
              <li>
                Job elapsed <strong>{fmtSeconds(long.job_elapsed_s)}</strong> after <strong>{fmtSeconds(long.queue_wait_s)}</strong> queue
                wait; peak VRAM <strong>{long.engine.peak_vram_mb?.toFixed(2) ?? "—"} MB</strong>; OOM downgrades{" "}
                <strong>{long.engine.oom_downgrades ?? 0}</strong>; failed attempts <strong>{long.engine.failed_attempts ?? 0}</strong>.
              </li>
              <li>
                Engine windows: {long.engine.window_counts ? Object.entries(long.engine.window_counts).map(([k, v]) => `${k} = ${v}`).join(", ") : "—"}
                {" · "}inference total <strong>{((long.engine.inference_ms_total ?? 0) / 1000).toFixed(1)} s</strong>.
              </li>
              <li>
                {long.candidates
                  ? `Best candidate IoU ${fmtNumber(long.candidates.best_iou)} (R@.3 ${fmtNumber(long.candidates.recall_iou03)}, R@.5 ${fmtNumber(long.candidates.recall_iou05)}); predicted ${long.candidates.predicted_events} intervals with ${long.candidates.false_positives_iou03} false positives at IoU≥0.3; coverage ${fmtNumber(long.candidates.coverage)}; review load ${fmtNumber(long.candidates.review_load)}.`
                  : "Candidate evaluation unavailable."}
              </li>
              {long.cooperative_cancel_restart ? (
                <li>
                  Cooperative cancel + restart on {long.cooperative_cancel_restart.search}: cancel HTTP {long.cooperative_cancel_restart.cancel_http} →{" "}
                  {long.cooperative_cancel_restart.after_cancel.status} (canceled {long.cooperative_cancel_restart.after_cancel.canceled_videos}, “{long.cooperative_cancel_restart.after_cancel.error_message}”) → retry HTTP{" "}
                  {long.cooperative_cancel_restart.retry_http} → {long.cooperative_cancel_restart.retry_status} in{" "}
                  {fmtSeconds(long.cooperative_cancel_restart.retry_elapsed_s)}.
                </li>
              ) : null}
              <li className="muted">{long.limitations}</li>
            </ul>
          </Frame>
          <Frame className="bench-note">
            <h4>Environment & cold-load caveat</h4>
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
            <h3 id="bench-contract-heading">Plug-and-play adapter evaluation contract</h3>
            <p className="muted small">
              One adapter protocol in, deterministic model-free KPI JSON/CSV out. Adding a future model is an engineering
              integration (adapter + runner branch), not a spreadsheet exercise; see{" "}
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
            <div className="table-wrap">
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
              <h3 id="bench-local-heading">Local overlay runs (not committed)</h3>
              <p className="muted small">
                Optional allow-listed rows read from <code>eval_results/benchmark_kpis/</code> on this machine only;
                absent on a fresh clone.
              </p>
            </div>
            <span className="chip chip--partial">{b.local_overlay.length} local</span>
          </div>
          <div className="table-wrap">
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
                    <td className="right tabular">{run.n_units ?? "—"}</td>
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
        <h4>Governance notes for this page</h4>
        <ul className="bench-list">
          {b.evidence_notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
          <li>{b.verifier_architecture.mvp_consolidation}</li>
          <li className="muted">{b.verifier_architecture.extension_hook}</li>
        </ul>
        <p className="muted small">
          Source snapshot <code>{b.sources.snapshot}</code> · optional local overlay <code>{b.sources.local_overlay}</code>.
        </p>
      </Frame>
    </div>
  );
}
