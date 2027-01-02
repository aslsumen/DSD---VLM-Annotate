# Evidence

Machine-produced logs support the automated results below. The manual Safari result is a separate tester-reported record. The Beta and retail browser transcripts use repository-relative paths in place of workstation paths.

## Files

| File | Producer | What it proves |
|---|---|---|
| `smoke-e2e-20261105-170733.json` | `scripts/smoke_e2e.py` | 26/26 checks on a real 2-minute H.264/AAC video: upload, ffmpeg probe, async job via the real worker, candidate intervals in range, real clip extraction, clip decodability, annotation, async export, archive contents, corrected-boundary precedence, mock provenance |
| `smoke-e2e-20261115-180704.json` | `scripts/smoke_e2e.py` | The same 26 checks, re-run at the Sprint 2 close (different ids and paths, so a separate run rather than a copy) |
| `smoke-e2e-20261119-190452.json` | `scripts/smoke_e2e.py` | The same 26 checks, re-run on the Sprint 3 tree (most recent smoke run on `main`) |
| `openlabel-validation-20261128.txt` | `pytest backend/tests/test_export_openlabel.py` | `openlabel.json` from a real export validates against the official OpenLABEL 1.0.0 schema and `docs/export/export-schema.json`; the committed example validates against both |
| `pr56-integration-browser.txt` | `node frontend/qa/integration.cjs` (Playwright, Chromium + WebKit) | Review intervals and clamping, authenticated session recovery (retry / offline / timeout / replaced session), StrictMode timers, double-submit idempotency, polling serialisation, worker completion and logout 401 handling. It also records the gaps it observed rather than hiding them |
| [frontend-dataset-search-20261202.txt](frontend-dataset-search-20261202.txt) | Vitest, pytest, Ruff, production build and Playwright on macOS | Baseline and final results for native dataset/search integration, protected media and session recovery, including the observed WebKit upload failure and final browser runs |
| [Beta verification](frontend-dataset-search-beta-20261203.txt) | Vitest, production build and Playwright | Final regression and acceptance output, including both outstanding failures and HD playback measurements |
| [Retail browsers](retail-browsers-20261203.txt) | Edge Playwright channel, Firefox geckodriver and SafariDriver | Retail browser integration and initial WebDriver availability |
| [Native WebDriver](native-webdriver-20261203.txt) | Firefox geckodriver and SafariDriver diagnostics | Firefox manager/reviewer workflows and Safari session-creation timeout before app navigation |
| [Firefox regressions](firefox-regressions-20261203.txt) | Installed Firefox 161.0.1 via geckodriver | Search cancel/retry and idempotency, cross-tab recovery, transient failure and media cleanup |
| [Beta dataset UI](beta-dataset-ui-20261207.txt) | Vitest, production build, Playwright and pytest | Members, thumbnails and large review queues, with the failures also present on `main` |
| [Member removal, server thumbnails, offset paging](beta-dataset-ui-20261209.txt) | Vitest, production build and Playwright (Chromium + WebKit) | Removal flows and role limits, thumbnail route, every candidate of a 1,005-row queue, failed later page |
| [PR #79 review changes](beta-dataset-ui-20261208.txt) | Vitest, production build and Playwright (Chromium + WebKit) | Refreshed verdicts, partial candidate loading and the invitation membership step |
| [Gemini controlled eval](gemini-controlled-eval-2026-12-08.md) | `scripts/evaluate_gemini_grounding.py` | Single-batch vs 12 s windowed batching on a synthetic 54 s video: recall, retention, false positives, boundary error, latency and token use; recommendation to keep single-batch for Beta |
| [Issue #120 Search & Long-Video Acceptance](issue-120-search-acceptance-20261221.json) ([Report](../SEARCH_ACCEPTANCE_REPORT_2026-12-21.md), [Screenshots](issue-120-screenshots/)) | Playwright Chromium, `Gemini 3.5 Flash-Lite` (`1.0 fps` + `0.2 fps`), `VideoJev-4B` on RTX 3070 Laptop GPU | 5-format real video matrix (`.mp4/.mov/.m4v/.webm/.mkv` + `video/matroska` MIME fix), live prompt refinement & adapter UI polish, mixed `1m + 20m` progressive review/cancel/retry, Gemini `1.0 fps` 10/20/30-min post-429-backoff runs, and VideoJev-4B 5/10/20/30-min GPU runs (0 OOM, cancel 49 ms / retry 42 ms) |

The 3 December 2026 [manual Safari result](../QA_FRONTEND_DATASET_SEARCH_BETA.md#manual-safari-acceptance--3-december-2026) covers 20 videos, four searches, 117 candidates overall and a combined list of 69 candidates. It records tester observations separately from SafariDriver diagnostics.

Each run creates a new timestamped file; keep them all (they are cheap) and reference the one used in the
weekly report.

## How to reproduce

```powershell
# end-to-end slice with real ffmpeg (writes a new smoke-e2e-<timestamp>.json)
.\.venv\Scripts\python.exe scripts\smoke_e2e.py

# OpenLABEL schema validation
.\.venv\Scripts\python.exe -m pytest backend\tests\test_export_openlabel.py -q

# browser integration (Chromium + WebKit; needs the frontend built and Playwright installed)
cd frontend; npm run test:browser
```

`smoke_e2e.py` creates a synthetic video with ffmpeg (`testsrc` + `sine`), runs the API in-process, processes the
job with the real worker, labels a candidate, exports a ZIP and verifies it, then writes the JSON file.

## What this evidence does **not** prove

- Any model accuracy: candidate intervals come from the **mock adapter** (no pixels analysed).
- Behaviour on 10–30 minute real footage. The standalone smoke used a 2-minute synthetic clip and the migration scale run included three five-minute HD fixtures.
- Real VideoJev inference: the engine was exercised on CPU only in these runs.
- Multi-user or concurrent-worker behaviour beyond the cases listed in `pr56-integration-browser.txt`.
- Anything in continuous integration: this repository has **no CI workflow**, so every file here is a local run.

Those gaps are listed in [../TEST_PLAN.md](../TEST_PLAN.md) §6 and in the risk register.
