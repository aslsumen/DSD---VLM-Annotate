# Week 04 Report — 2026-11-16 → 2026-11-22

**Sprint:** 3 (2026-11-16 → 2026-11-29) · **Status:** final, reconstructed after week close (draft 2026-11-19; finalised 2026-12-19 from git history)
**Team capacity:** still not supplied by the team

> Originally drafted mid-week on 2026-11-19. Finalised on 2026-12-19 from the actual commits dated 2026-11-16..22:
> `git log --since=2026-11-16 --until=2026-11-23 --no-merges` = **24 commits**. Upload/presentation evidence and
> customer answers are recorded only where they exist in this repository; nothing is assumed. The 90-test count
> below is the draft-time snapshot, not a current count (current gates: `ACCEPTANCE_TEST_REPORT_2026-12.md`).

## 1. Goal

Deliver the Status presentation, publish the Sprint 2 review/retrospective, and start Sprint 3 with accounts,
global roles, datasets and the export schema.

## 2. Done this week

| Item | Status | Evidence |
|---|---|---|
| Repository onboarding fixed (clone → run) | **Done** | `scripts/setup.ps1`, `scripts/setup.sh`; clean-clone verification |
| Status deck ready (12 slides) | **Done 2026-11-15** | `presentations/03-status.pptx` |
| Sprint 2 review/retrospective decks | **Done 2026-11-15** | `presentations/sprint-02-*.pptx` |
| OpenLABEL export schema draft | **PR #47 open** (docs + example + validation) | `docs/export/` |
| Auth data model + migration | **In review** | `feat/auth-datasets`, migration `d03f1c4ffd30` |
| Login/logout/session/lockout API | **In review** | `app/api/auth.py`, `test_auth.py` |
| Invitations (single-use, 48 h) | **In review** | `app/api/auth.py`, `test_auth.py` |
| Global roles + dataset scoping | **In review** | `app/deps.py`, `app/api/datasets.py` |
| Dataset CRUD + memberships | **In review** | `app/api/datasets.py`, `test_datasets.py` |

**Verification:** 90 backend tests passing (10 new); ruff clean; migration verified on a fresh database with
`alembic check` and a bootstrap → login → dataset call against the migrated schema.

## 3. Not done / unverified

| Item | Status | Why |
|---|---|---|
| Status presentation (2026-11-17) | **UNVERIFIED** | No presentation notes or upload evidence recorded |
| Login/invitation UI | Not started | Frontend pair scheduled after the API contract |
| Refresh tokens, password reset | Not started | Should-priority, after the Alpha gate |
| Project/video/job routes on sessions | Not started | Needs signed media URLs first (R-18) |
| Video-to-dataset migration | Not started | Dataset entity exists; videos still belong to projects |
| Real 10–30 min video validation | Not run | Carried from Sprint 2 |
| Capacity table, supervisor access, guidelines | Open | Human actions |

## 4. Next (Fri 20 – Sun 22)

1. Merge/review `feat/auth-datasets` and PR #47.
2. Frontend: login, invitation acceptance, dataset list/detail.
3. Decide the Project → Dataset migration (videos, jobs, exports).
4. Run one real 10–30 minute video and save the evidence.
5. Update the Sprint 3 burndown and the Alpha deck outline (upload 2026-11-30 23:59).

## 5. Dependencies

- Client answers on privacy, reviewer attribution, dataset meaning and JSON fields.
- Gemini key status and privacy approval.
- Team capacity and supervisor access.

## 6. Post-week factual addendum (written 2026-12-19 from git history)

- **Merged/implemented by 2026-11-22 visible in `main` history:** session auth/invitations/datasets (`fd73a94`, 2026-11-19),
  frontend redesign aligned to v1.2 (`6eb4721`, 2026-11-19), Search/SearchVideo fan-out and status aggregation
  (`acc2ead`, `e045196`, `d865056`, `d8b8aa8`, `c0a8c92`, 2026-11-20/21), OpenLABEL schema/review draft (`847c9c0`, 11-19),
  search retry/deletion (`1503292`, 11-19), cross-platform onboarding/setup (`0f46429`, 11-16).
- **Still unverified/not done at week end:** Status presentation (2026-11-17) and any upload evidence; login/dataset UI
  integration; Alpha deck/source; refresh/password reset (implemented later, 2026-12-11); signed media URLs (media cookie
  implemented later); real 10–30 minute validation; team capacity/supervisor access/guidelines.
- **Assessment:** technical Sprint 3 foundation advanced well; course evidence for the Status presentation remained
  unrecorded. No meeting attendance, upload confirmation or customer feedback is inferred from commit activity.
