# Week 05 Report — 2026-11-23 → 2026-11-29

**Sprint:** 3 (2026-11-16 → 2026-11-29) · **Status:** Sprint 3 closed at the Alpha gate
**Team capacity:** still not supplied by the team

> Written 2026-11-30 from the repository state at `958e119`. Only artifacts that exist in this repository are
> recorded as done; anything reported only in chat is listed as unverified.

## 1. Goal

Close Sprint 3 with a testable Alpha prototype: sign-in with global roles, assigned datasets, one prompt over all
videos of a dataset, review with a final decision, OpenLABEL JSON export, and the Alpha deck uploaded by
2026-11-30 23:59.

## 2. Done this week

| Item | Status | Evidence |
|---|---|---|
| Held-out long-video benchmark published | **Done 2026-11-23** | PR #53, `video_grounding/docs/EVALUATION.md` |
| Per-video VideoJev feature cache | **Done 2026-11-24** | PR #54 |
| Sign-in / invitation / recovery screens | **Merged 2026-11-25** | PR #52, `frontend/src/pages/AuthPages.tsx` |
| Search lifecycle hardening (cancel, reaper, retry, video delete, idempotency scope) | **Merged 2026-11-28** | PR #51, `backend/tests/test_searches.py` |
| OpenLABEL 1.0.0 `openlabel.json` in the export ZIP | **Merged 2026-11-28** | PR #47, `docs/evidence/openlabel-validation-20261128.txt` |
| Frontend session review + review-bound clamping | **Merged 2026-11-28** | PR #56, `docs/evidence/pr56-integration-browser.txt` |
| Evaluation KPIs: acceptance rate dropped | **Done 2026-11-28** | PR #57 |
| Search progress across every engine phase | **Merged 2026-11-29** | PR #58 |
| One-command start (`scripts/vlm.ps1`, `scripts/vlm.sh`, `app.cli create-admin`) | **Merged 2026-11-29** | PR #59 |

**Verification re-run on 2026-11-30 (Windows, Python 3.14):** 204 backend tests collected, **203 passed, 1 failed** —
the failure is `test_cli_and_paths.py::test_relative_paths_resolve_against_repo_root_not_cwd`, a drive-letter
percent-encoding gap in the test itself, not in the API. `ruff check` clean on the changed files. Frontend:
**104 unit tests passed** (`npm test`). The engine suite was not re-run (no GPU on this machine).

**Commits in the window:** 39 including merge commits, across PRs #47, #51, #52, #53, #54, #56, #57, #58 and #59.

## 3. Not done / unverified

| Item | Status | Why |
|---|---|---|
| Sprint 3 exit criteria | **1 of 7 checked** | Only the detector-on-a-public-test-set criterion is marked done, and its target was not met |
| Alpha deck (S3-14) | **Does not exist** at `presentations/` | Due 2026-11-30 23:59; presentation 2026-12-01 |
| Dataset/search UI cutover (S3-08) | Not done | Integration QA on 2026-11-28: a native dataset with two processed videos was still absent from the signed-in UI; `/datasets` and `/searches` have no UI consumer |
| Final/irreversible review (REV-3, REV-5) | Not implemented | The API still upserts and deletes annotations without a review lock; concurrent PUTs both return 200 |
| Dataset-scoped export API | Not implemented | `dataset_exports.project_id` is still NOT NULL; only project ZIPs export |
| Real 10–30 minute video validation (S3-15) | Not run | Carried from Sprint 2; only a 52-second public clip passed the real-engine smoke |
| Membership revocation | Not implemented | No `DELETE /datasets/{id}/members` |
| `feat/auth-refresh-reset` (refresh rotation, password reset) | **Open branch**, 4 commits | PR not opened: it builds on the unmerged export commit |
| `feat/export-job` (OpenLABEL v1.1 alignment) | **Open**, 1 commit | PR #61 still open at the time of writing |
| Requirements/Design docs at v1.2 | Partial | `REQUIREMENTS.md` misses DS-6, DS-7, PR-3, REV-5; `DESIGN_DESCRIPTION.md` still v1.1 + CE-2 |
| Capacity table, supervisor access, guidelines | Open | Human actions; the guidelines remain behind a FER login wall |
| Continuous integration | **None** | `.github/` has issue templates only; no workflow runs on push or PR |

## 4. Next (Sprint 4: 2026-11-30 → 2026-12-13)

1. Upload the Alpha deck by 2026-11-30 23:59 and present on 2026-12-01.
2. Merge `feat/export-job` and `feat/auth-refresh-reset` (refresh UI and contract docs still missing).
3. Cut the UI over to `/datasets` and `/searches`; this is the Alpha criterion that currently fails.
4. Implement the final review decision and the reviewer identity (REV-3/REV-5).
5. Add the dataset-scoped export API; align `openlabel.json` with whatever the customer confirms on 4 December.
6. Run one real 10–30 minute video end-to-end and save the evidence JSON.
7. Add a minimal CI workflow so the suite runs on push (currently nothing does).

**Beta gate:** 2026-12-13 · Beta deck upload: 2026-12-14 · Beta presentation: 2026-12-15.

## 5. Dependencies

- Customer answers on privacy for external model calls, reviewer attribution, meaning of "dataset" and JSON fields
  (next client meeting 2026-12-04 10:00).
- Compute decision (the real engine needs Linux/WSL2 + NVIDIA CUDA; Windows cannot install it).
- Team capacity and supervisor access to the living artifacts.
