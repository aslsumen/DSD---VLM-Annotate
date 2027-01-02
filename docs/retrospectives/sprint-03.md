# Sprint 3 Retrospective — evidence-based reconstruction

**Sprint:** 3 (2026-11-16 → 2026-11-29) · **Retro written:** 2026-12-19 from repository facts
**Type:** archival static presentation source → Markdown (PPTX not generated); no team retrospective meeting is recorded and no team sentiment is invented.

## 1. What went well (verifiable)

| Observation | Evidence |
|---|---|
| Vertical slice expanded from projects to real accounts, global roles, datasets, memberships and searches | `fd73a94`, `acc2ead`, `e045196`; migrations `d03f1c4ffd30`, `e5b9c3d7a2f1` |
| Asynchronous search lifecycle matured: fan-out, progress across engine phases, cancel/retry, reconciliation | commits 2026-11-20..29 (`1503292`, `c37c1f8`, `1850cbf`, `8eeb6c8`); `test_searches.py` |
| Real grounding engine and adapter were integrated with honest KPI research (later 53-video held-out reference) | `video_grounding/`, `EVALUATION.md`, `benchmarks/results/2026-12-04/heldout.json` |
| Packaging improved: one-command launchers, setup scripts, admin CLI, model-independent data directory | `7135f03` (11-28), `0f46429`, `docs/INSTALLATION_MANUAL.md` |
| QA increasingly evidence-based (browser integration, OpenLABEL validation) | `docs/evidence/`, `ca8f620`, `3db2481` |

## 2. What did not go well

| Problem | Evidence | Impact |
|---|---|---|
| Alpha deck/upload and presentation feedback missing | No Alpha file in `presentations/`; upload checklist unchecked; no minutes | Course evidence gap; Alpha presentation unverified |
| Sprint 3 review/retrospective not produced | Only S1/S2 reports existed before 2026-12-19 | Continuous Scrum obligation missed |
| Scope kept changing through customer answers and review rules | CE-2 (global roles, invitations), 4 Dec review rules; later independent annotations | Requirements/design/traceability drift; mitigated by 12-19 re-baseline |
| Frontend lagged backend at gate | Sprint-3 review-by-UI not cut over by 11-29 | Alpha not demonstrable end-to-end in native UI then |
| No team capacity/hours, supervisor access, official guidelines | Headers show capacity `not supplied`; register says supervisor access not configured | Planning/burndown not credible as team data; guideline compliance provisional |
| Risk of overstating real-model evidence | Only public-clip/short-sample evidence; no 20–30-min/product footage | Must keep historical 53-video and matched-sample limits explicit |

## 3. Root causes

1. Course artifacts (decks, uploads, retros) were treated as follow-up work rather than sprint-exit deliverables.
2. Feature breadth expanded faster than end-to-end UI cutover and documentation reconciliation.
3. Team availability/ownership data was never recorded, so deadlines could not be capacity-checked.
4. The repo's documentation was updated in patches (README/requirements/test plan lagged code).

## 4. Actions (owner role; carried status at 2026-12-19)

| # | Action | Owner (role) | Due | Status 2026-12-19 |
|---|---|---|---|---|
| A3-1 | Produce and upload the Alpha deck; record presentation/feedback evidence | Scrum Master + team | 2026-11-30 | **OPEN** — no deck/evidence; archive blueprint added at `presentations/source/04-alpha-05-beta-archive-outlines.md` |
| A3-2 | Write Sprint 3 review/retrospective | Scrum Master | after 11-29 | **Markdown completed 2026-12-19**; deck/PPTX + upload PENDING HUMAN ACTION |
| A3-3 | Cut UI over to datasets/searches with auth guard | Frontend | Sprint 4 | **DONE in later Dec commits**; fresh browser QA 2026-12-19 |
| A3-4 | Implement refresh/reset, dataset exports, review integrity, CI | Backend/QA | Sprint 4 | **DONE in Dec**; see report §1.2/§10.4 |
| A3-5 | Record capacity, names, supervisor access, guidelines | Product Owner | Sprint 4 | **OPEN / PENDING TEAM CONFIRMATION** |
| A3-6 | Keep evidence/limitations explicit; never present historical metrics as fresh | All | continuous | **Reinforced 2026-12-19** (report callout; README/MVP scope) |

## 5. Experiment / process change

Keep a single truth register (`docs/course/DSD_DELIVERABLES_REGISTER.md`) and prepare each sprint's review/retrospective
**Markdown evidence** in the final week; treat deck assembly/upload as a scheduled human task with confirmation. This
was applied for Sprints 4–5 evidence on 2026-12-19; team adoption still needs human confirmation.
