# docs/ — design, contracts, deployment docs and course deliverables

This directory mixes two kinds of material: **engineering docs** (must match the code) and **course deliverables / process records** (kept by date, not updated with the code). When changing code, maintain only the former; the source of truth for current state is the root `AGENTS.md` and each subdirectory's `AGENTS.md`, and the docs here are deeper reference. Docs are mostly in English.

## Engineering docs (keep in sync with code)

| File | Content | When it must change |
|---|---|---|
| `API_CONTRACTS.md` | HTTP contract | When changing `backend/app/schemas.py` or routes, **in the same commit** |
| `DATABASE_SCHEMA.md` | Table structure | When adding an Alembic migration |
| `DATASET_FORMAT.md` + `export/` | Export ZIP spec (manifest/labels/openlabel), JSON schemas, examples | When changing `_run_export_job` / `_openlabel_document` |
| `ARCHITECTURE.md` | §2 target architecture, §3 current state (includes the feature-cache description), §4 gaps and migration | When mechanisms change; **note the target state (Postgres/Redis/Celery/MinIO/Compose) is not implemented**; the test counts in §3 are outdated |
| `INSTALLATION_MANUAL.md` / `USER_MANUAL.md` / `DEMO_RUNBOOK.md` | Deployment, usage, demo; installation manual §5.1 is the real-model (videojev) enablement steps | When startup/config changes (#59 moved startup to `scripts/vlm.sh`/`vlm.ps1` and synced installation manual §3.1–3.2; the other manuals were not checked one by one) |
| `TEST_PLAN.md` | Test layers and per-file test inventory | When adding/removing test files |
| `decisions/ADR-0001…0007` | Settled decisions: DB queue, timestamp contract, unreviewed = no annotation, interim choices, local storage interface, optional Bearer, videojev adapter | Add a new ADR for a new technical decision; never change the conclusion of an old ADR |
| `project_to_dataset_mapping.md` | Migration mapping from old `projects/actions/jobs` → `datasets/searches/search_videos`; backend layer implemented, frontend not switched | When the frontend switches over |
| `MODEL_EVALUATION.md` | Sprint 2 model-selection evaluation (historical); current evaluation data is in `video_grounding/docs/EVALUATION.md` | — |

## Requirements and client input

`REQUIREMENTS.md`, `DESIGN_DESCRIPTION.md` (aligned with the team's v1.1/v1.2 docs; requirement IDs DS-/PR-/DET-/REV-/EXP-/USR-/NFR- are referenced in the code and the frontend README), `customer/CUSTOMER_DECISIONS.md` (summary of the client's written answers; CE-2 belongs to v1.2), `inputs/` (the client's original PDF/DOCX, binary, do not edit), `CLIENT_MEETING_BRIEF_*` (including docx/pdf exports).

## Course deliverables and process records (process, not current state)

`PROJECT_PLAN.md`, `PRODUCT_BACKLOG.md`, `SPRINT_BACKLOG*.md`, `SPRINT_BURNDOWN.md` (+ `burndown/`, `scripts/render_burndown.py`), `RISK_REGISTER.md`, `RELEASE_NOTES.md`, `TEAM_WORKING_AGREEMENTS.md`, `weekly-reports/`, `sprint-reviews/`, `retrospectives/`, `meeting-minutes/`, `course/` (calendar, deliverable register, official guideline checklist), `evidence/` (machine evidence JSON/TXT produced by scripts, never hand-written).
`IMPLEMENTATION_LOG.md` is a chronological change log (1000+ lines; section order is whatever the file says) and `as-built/IMPLEMENTED_BASELINE_2026-11-05.md` is the historical 11-05 baseline; **neither represents the current state**.

## Conventions and pitfalls

- Never fabricate meeting minutes/evidence: `TEAM_WORKING_AGREEMENTS.md` and `evidence/README.md` explicitly require real outputs only.
- `.md` → `.docx`: `python scripts/md_to_docx.py in.md out.docx [title]` (needs python-docx; supports the Markdown subset used in docs/).
- Slides live in `presentations/` (generated from `content/`), not here.
- Commands/numbers in docs may go stale with the code (e.g. test counts, startup steps); the code, `package.json`, `pyproject.toml` and the actual `--collect-only` win.
