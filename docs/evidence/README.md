# Evidence

Machine-produced evidence for claims made in the documents and decks. Nothing here is hand-written output:
each file is the result of a command or script that actually ran.

## Files

| File | Producer | What it proves |
|---|---|---|
| `smoke-e2e-20261105-170733.json` | `scripts/smoke_e2e.py` | 26/26 checks on a real 2-minute H.264/AAC video: upload, ffmpeg probe, async job via the real worker, candidate intervals in range, real clip extraction, clip decodability, annotation, async export, archive contents, corrected-boundary precedence, mock provenance |
| `smoke-e2e-20261115-180704.json` | `scripts/smoke_e2e.py` | The same 26 checks, re-run at the Sprint 2 close (different ids and paths, so a separate run rather than a copy) |
| `smoke-e2e-20261119-190452.json` | `scripts/smoke_e2e.py` | The same 26 checks, re-run on the Sprint 3 tree (most recent smoke run on `main`) |
| `openlabel-validation-20261128.txt` | `pytest backend/tests/test_export_openlabel.py` | `openlabel.json` from a real export validates against the official OpenLABEL 1.0.0 schema and `docs/export/export-schema.json`; the committed example validates against both |
| `pr56-integration-browser.txt` | `node frontend/qa/integration.cjs` (Playwright, Chromium + WebKit) | Review intervals and clamping, authenticated session recovery (retry / offline / timeout / replaced session), StrictMode timers, double-submit idempotency, polling serialisation, worker completion and logout 401 handling. It also records the gaps it observed rather than hiding them |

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
- Behaviour on 10–30 minute real footage (only a 2-minute synthetic clip is used).
- Real VideoJev inference: the engine was exercised on CPU only in these runs.
- Multi-user or concurrent-worker behaviour beyond the cases listed in `pr56-integration-browser.txt`.
- Anything in continuous integration: this repository has **no CI workflow**, so every file here is a local run.

Those gaps are listed in [../TEST_PLAN.md](../TEST_PLAN.md) §6 and in the risk register.
