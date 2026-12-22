# Acceptance Test Plan — VLM Annotate (December 2026)

**Status:** planned / ready for execution · **Date:** 2026-12-22 · **Basis:** Requirements Definition v1.4 ([REQUIREMENTS.md](REQUIREMENTS.md))
**Distinct from:** [ACCEPTANCE_TEST_REPORT_2026-12.md](ACCEPTANCE_TEST_REPORT_2026-12.md), the executed developer run.

## 1. Background and references

VLM Annotate finds events described in plain language in video datasets. Acceptance testing shows, with the customer, that the delivered product meets the agreed requirements.

| Reference | Version |
|---|---|
| Requirements Definition (IDs used in this plan) | v1.4, Dec 22 |
| Design Description | v1.4, Dec 22 |
| Customer meetings and emails (CM – CM4, CE – CE3, SM) | Oct 30 – Dec 18 |
| Developer test plan (automated levels) | v2.0, Dec 19 |
| Executed developer acceptance run | Dec 18–19 |
| Installation and user manuals, export format | Dec 19 |
| Final MVP scope and future work | Dec 19 |

## 2. Test levels

**1 · Automated regression**

- Backend, frontend, engine, end-to-end and browser tests, run in CI
- Run by the team before every session
- Entry criterion: all green on the build under test

**2 · Customer acceptance tests**

- AT-01 to AT-36, run in the interface
- By the customer, or with the customer and a team guide
- Main evidence that each requirement is met

**3 · Review and inspection**

- What the interface cannot show: KPIs, engine, password storage, data location
- Scope deferrals signed by the customer
- Customer signs the interpretation

## 3. Roles, environment and data

| Role | Person | Task |
|---|---|---|
| Test owner | Judith Perez (PO) | Prepares, records, collects signatures |
| Tester | Gordan Kreković (customer) | Runs or watches each test, decides pass/fail |
| Release lead | Antonio Calvache Vidal | Build under test, CI, release notes |
| Guides | One team member per area | Explain the steps, prepare data |
| Recorder | Aslı Sümen (SM) | Result sheet: date, build, result, evidence |

**Environment and data**

- Fresh instance, isolated data folder, sign-in required, worker running
- Models: mock (workflow), VideoJev-4B on GPU, Gemini with key
- Accounts: Ada (Admin), Dora and Dan (Dataset Admins), Anna and Bruno (Annotators)
- Public videos only: 3 HD 5-min MP4, 1 extra, 1 of 30 min, 1 .mov, 1 fake file, 20+ short clips, 1 with a repeated action
- Chrome, Firefox, Edge on desktop; Android and iPhone

## 4. Entry and exit criteria, results and severity

**Entry**

- Release commit on main, CI green
- Database at the single migration head
- Instance, accounts and data ready
- Dry run of every procedure done by the team

**Exit**

- Every Must test PASS, or PASS WITH LIMITATION accepted in writing
- No open Blocker or Critical defect
- Deferrals and KPI interpretation signed
- Evidence stored in docs/evidence

**Results and severity**

- PASS · PASS WITH LIMITATION · FAIL · BLOCKED · DEFERRED
- Blocker: data loss, leak, unusable flow
- Critical: security, access, wrong export
- Major: workaround exists · Minor: cosmetic
- Each result: date, tester, build, evidence, defect ID

## 5. Schedule

| Date | Activity | Who |
|---|---|---|
| Dec 21 | Team review of the plan | Whole team |
| Dec 21 – 24 | Dry run of every procedure; fixes of known deviations | Team, test guides |
| Dec 25 | Acceptance Test Plan uploaded | Product Owner |
| Session to agree | Execution of AT-01 to AT-36 with the customer | Customer, PO, guides |
| Jan 4, 2027 | Acceptance Test Report | Product Owner, Scrum Master |
| Jan 8, 2027 | MVP hand-over, KPI review and sign-off with the customer | Customer, team |
| Jan 12, 2027 | Final presentation | Whole team |

## 6. List of tests

"Expected on current build" reflects `main` on 2026-12-22 (code review, tests not re-run).

| ID | Test name | Tested requirements | Priority | Expected on current build |
|---|---|---|---|---|
| AT-01 | Sign in and sign out | USR-1, NFR-12 | Must | Ready |
| AT-02 | Invitation by the Administrator | USR-5, USR-2, NFR-11 | Must | Ready (link shared by hand) |
| AT-03 | Invitation by a Dataset Administrator | USR-4, USR-5 | Should | Deviation: Annotators only |
| AT-04 | Role permissions | USR-2, DS-1, PR-1, PR-4, EXP-1 | Must | Ready |
| AT-05 | Dataset assignment and visibility | USR-3, USR-4, DS-2 | Must | Ready |
| AT-06 | Password reset | USR-6, NFR-11, NFR-12 | Should | Limitation: admin link, no email |
| AT-07 | Deactivation and role change | USR-7 | Should | Ready (Administrator only) |
| AT-08 | Sign-out after inactivity | NFR-13 | Should | Ready (2 h) |
| AT-09 | Failed sign-in limit | NFR-14 | Should | Defect: lock reveals account |
| AT-10 | Dataset and HD video upload | DS-1, DS-2, DS-4, NFR-4 | Must | Deviation: non-MP4 accepted |
| AT-11 | One dataset per video | DS-6 | Must | To verify in dry run |
| AT-12 | Videos added to a dataset with searches | DS-7 | Should | Deviation: manual per search |
| AT-13 | Long video (30 min) | DS-5, ENG-13, NFR-3 | Could | Ready; VideoJev-4B to run |
| AT-14 | Search in the background | DS-3, PR-1, DET-2, DET-3, DET-5 | Must | Ready |
| AT-15 | Several prompts, prompt reuse | PR-1, PR-2 | Must | Limitation: reuse, no edit |
| AT-16 | Prompt title | PR-3 | Could | To verify in dry run |
| AT-17 | Improve prompt | PR-4, NFR-8 | Could | Ready (Gemini key) |
| AT-18 | Cancel, failure, restart | NFR-9, DET-3, DET-6, ENG-9 | Should | Ready |
| AT-19 | Candidate preview and playback | REV-1 | Must | Ready |
| AT-20 | Adjust timestamps | REV-2, REV-6, DET-2, ENG-7 | Must | Ready |
| AT-21 | Decisions, progress, score | REV-3, REV-4, DET-4 | Must | Ready |
| AT-22 | Independent annotations | REV-5 | Must | Ready |
| AT-23 | Outdated save refused | REV-5, NFR-13 | Must | Ready |
| AT-24 | One list, status filter, 20+ videos | NFR-7 | Must | Ready; scale not tested |
| AT-25 | Review on a phone | NFR-2 | Could | Emulated phone only |
| AT-26 | Export | EXP-1, EXP-2, EXP-5 | Must | Deviation: negatives always in |
| AT-27 | Desktop browsers | NFR-1 | Must | Chrome only so far |
| AT-28 | Processing time | NFR-3 | Must | Partial evidence |
| AT-29 | Detection quality (KPIs) | NFR-5, DET-1 | Must | Partial evidence |
| AT-30 | Detection engine requirements | ENG-1 to ENG-13 | Must/Should | Evidence review |
| AT-31 | Replaceable model | NFR-6, ENG-10, DET-1 | Should | Ready |
| AT-32 | Data protection | NFR-8, ENG-12 | Must | Ready; deployment open |
| AT-33 | Installation by an outsider | NFR-10 | Must | Not repeated yet |
| AT-34 | Password and link storage | NFR-11 | Must | Ready |
| AT-35 | Scope confirmation | EXP-3, EXP-4, SRCH-1, US-6, US-7 | Could | Deferred |
| AT-36 | End-to-end walkthrough | US-1 to US-5 | Must | Ready |

## 7. Test specifications

| Test | Requirements | Procedure (summary) | Pass if |
|---|---|---|---|
| AT-01 Sign in and sign out | USR-1, NFR-12, US-5 | Open the app without a session; sign in as Ada with email; open a dataset in two tabs; sign out in tab 1; reopen the dataset URL; act in tab 2 | Only the sign-in page before sign-in; email, no username; after sign-out both tabs refused, no data shown |
| AT-02 Invitation by the Administrator | USR-5, USR-2, NFR-11 | Ada: Users → Invite user (Dora, Dataset Admin); open the link from the email or copy it: 7-character password, then 8+; open link again; invite Anna as Annotator | Three roles offered; invitation emailed (or link shared); short password refused; account created with its role; used link refused |
| AT-03 Invitation by a Dataset Administrator | USR-4, USR-5 | Dora: dataset → Members → Invite new user; invite Bruno (Annotator), Dan (Dataset Admin); try Administrator | Annotator and Dataset Admin invited; Administrator not offered or refused |
| AT-04 Role permissions | USR-2, DS-1, PR-1, PR-4, EXP-1 | Anna opens the dataset, looks for upload, New search, Improve prompt, Export; types Export, Users, Benchmarks URLs; Dora opens Users and Benchmarks | Anna: no upload, search, prompt or export, URLs refused; Dora refused on Admin pages; Ada sees all |
| AT-05 Dataset assignment | USR-3, USR-4, DS-2 | Ada creates Kitchen and Driving, adds Dora and Anna to Kitchen at once; both sign in; Dora creates Warehouse, opens Driving by URL; Ada removes Anna | Anna sees Kitchen only; Dora sees Kitchen and Warehouse, Driving refused; after removal Anna loses Kitchen, her decisions kept |
| AT-06 Password reset | USR-6, NFR-11, NFR-12 | Anna signed in (tab A); Forgot password, or Ada: Users → Reset password; set new password; open link again; act in tab A; sign in old/new | Link received by email or shared by the Administrator; works once; tab A signed out; old password refused, new works |
| AT-07 Deactivation and role change | USR-7 | Ada: Users → change a role, deactivate Bruno; Bruno tries to sign in; Ada reactivates him; Dora looks for these actions | Bruno cannot sign in until reactivated; annotations kept; not available to Dataset Admins |
| AT-08 Sign-out after inactivity | NFR-13 | Instance with 120 s limit; Anna edits a candidate without saving, waits 150 s on the Datasets list, clicks; signs in again; control run with a click every 60 s | Message: signed out after inactivity; old session refused; unsaved change offered back; control session stays active; default 2 h |
| AT-09 Failed sign-in limit | NFR-14 | Instance with 1-min block: Bruno's email with 5 wrong passwords, then the right one; after the block, sign in; 6 attempts with an unknown email; compare messages | 6th attempt refused even with right password; works after the block; same message for existing and unknown email |
| AT-10 Dataset and HD upload | DS-1, DS-2, DS-4, NFR-4, US-1 | Dora creates Kitchen with a name only; uploads three 5-min MP4 (720p, 1080p); uploads a text file named .mp4, then a .mov | Videos ready, listed with duration and resolution; fake file refused with a clear message; .mov refused (MP4 only) |
| AT-11 One dataset per video | DS-6 | Upload a Kitchen video into Driving, with the same name and with another name; run a search in each dataset | A video belongs to one dataset; a copy under another name is a separate video; no results across datasets |
| AT-12 Videos added to a dataset with searches | DS-7, US-1 | Kitchen has two searches; Dora uploads one more video; cancels the confirmation, then confirms; opens each search | Confirmation asked; each search runs on the new video only, same prompt; earlier results kept |
| AT-13 Long video (30 min) | DS-5, ENG-13, NFR-3 | Upload a 30-min MP4; search with mock, then VideoJev-4B on GPU; record time and peak GPU memory | Video ready; search done; candidates within the video; no stop on GPU memory |
| AT-14 Search in the background | DS-3, PR-1, DET-2, DET-3, DET-5, US-2 | Dora: Kitchen → New search; long free-text prompt; mock; Run search; close the tab; return after 2 min; open Stages; review finished videos while others run | Long prompt accepted; status kept after closing; progress per video and search; candidates of finished videos reviewable; start/end in min:s |
| AT-15 Several prompts, reuse | PR-1, PR-2 | Run a second prompt on Kitchen; from the first search, start a new search with its prompt changed | Searches listed separately with their own candidates; an earlier prompt can be reused and changed |
| AT-16 Prompt title | PR-3 | Run a prompt over 60 characters without title, and one with a typed title; look at lists and review; open the full prompt | Short title (first words or typed); full prompt shown on demand |
| AT-17 Improve prompt | PR-4, NFR-8 | Type a short prompt → Improve prompt → Discard; again with guidance → Apply; run; retry without key or network | Discard keeps the text, Apply replaces it; same event, nothing added; error keeps the prompt; only text sent to Gemini |
| AT-18 Cancel, failure, restart | NFR-9, DET-3, DET-6, ENG-9 | Cancel a search on three videos; Retry (also with VideoJev-4B); run with Gemini and no key; fix and restart | Shown as Canceled; finished videos keep candidates; Retry completes, VideoJev-4B from saved progress; readable error, restart without new upload |
| AT-19 Preview and playback | REV-1, US-3 | Open the review; check thumbnails; select a candidate; Play selected interval, Play full context; move before and after | Every row has a thumbnail or a placeholder; full video plays from the start time; interval playback stops at the end |
| AT-20 Adjust timestamps | REV-2, REV-6, DET-2, ENG-7 | Step frame by frame, Set Start and Set End; switch Frames / Seconds; try end before start; accept, reload; export and measure the clip | Times shown in min:s and kept after reload; end before start cannot be saved; clip matches the corrected times, margin stored separately |
| AT-21 Decisions, progress, score | REV-3, REV-4, DET-4 | Accept 1, reject 2, read counter; change 2; Clear decision on 1; filter by status, sort by score | Counter follows each action; decision can be changed; cleared = unreviewed, not rejected; sort by score works |
| AT-22 Independent annotations | REV-5, US-3 | Anna and Bruno open the same candidate C; Anna accepts, Bruno rejects; Dora (Dataset Admin) opens it; all reload | Each user sees only their own decision; nobody is blocked or overwritten; administrators cannot see or change others’ decisions |
| AT-23 Outdated save refused | REV-5, NFR-13, US-3 | Anna opens C in tabs A and B; accepts in A; rejects in B (old version) | B refused, "Your draft is preserved"; A not overwritten; B offers to reuse or discard the draft |
| AT-24 One list, 20+ videos | NFR-7, US-3 | Upload 20+ short videos; run one search; open the review; use the status filter | One list with the number of videos; filter works; every candidate reachable; no filter by video |
| AT-25 Review on a phone | NFR-2 | On Chrome for Android and Safari for iPhone: sign in, play a candidate, adjust times, accept | No horizontal scrolling; controls reachable by finger; decision saved |

### Export (AT-26)

| Step | Procedure |
|---|---|
| Preconditions | Kitchen has one accepted, one rejected and one unreviewed candidate, and candidate C accepted by one user and rejected later by another |
| 1 | Dora: Export → Kitchen → OpenLABEL, default options → Create export → Download |
| 2 | Repeat including rejected and unreviewed candidates; then ActivityNet and THUMOS formats |
| 3 | Unzip; open openlabel.json, manifest.json, labels.csv; play the clips (optional schema check script) |
| 4 | In a dataset with nothing reviewed, try to export with the default options |

Pass if:

- OpenLABEL 1.0.0 JSON in the ZIP; dataset, video, prompt, start, end and status match the interface
- One action can have several intervals
- Rejected and unreviewed only in step 2; rejected marked as negatives
- C follows the latest saved decision (step 2: once, with 2 annotations)
- No reviewer name or email in the files
- Step 4 refused with a clear message; Annotators cannot export (AT-04)

### Non-functional, platform, scope and end-to-end

| Test | Requirements | Procedure (summary) | Pass if |
|---|---|---|---|
| AT-27 Desktop browsers | NFR-1 | Run AT-01, AT-14, AT-19, AT-21 and AT-26 in current Chrome, Firefox and Edge | Same results in each browser; no blocking display problem |
| AT-28 Processing time | NFR-3, US-2 | Search with VideoJev-4B on the reference dataset agreed with the customer; record the time to all candidates | Done within 24 hours |
| AT-29 Detection quality | NFR-5, DET-1 | Review Admin → Benchmarks and the model evaluation with the customer; compare with RD §4.9 targets; optional live search on a customer-like video | Each KPI measured and reported against its target; missed target reported as not passed; customer signs |
| AT-31 Replaceable model | NFR-6, ENG-10, DET-1 | Same prompt and dataset with mock, Gemini, then VideoJev-4B | Only the model choice changes; review and export unchanged; unavailable model shown as such |
| AT-32 Data protection | NFR-8, ENG-12 | Checklist with the customer: where videos, database and exports are stored; what goes to Gemini; VideoJev-4B offline; public data only | Customer confirms the deployment or records conditions |
| AT-33 Installation by an outsider | NFR-10 | A supervisor or the customer installs on a clean machine with the installation manual only, then runs AT-01 | App runs and AT-01 passes without help; time and problems recorded |
| AT-34 Password and link storage | NFR-11 | Show the users table, stored invitation and reset tokens, and the tests for reuse and 48 h expiry | No password or token in clear text; used or expired link refused |
| AT-35 Scope confirmation | EXP-3, EXP-4, SRCH-1, US-6, US-7 | PO lists the requirements not delivered and the final scope document | Customer signs each deferral; an item not accepted is a FAIL |
| AT-36 End-to-end walkthrough | US-1 to US-5 | Customer alone: sign in, dataset, 3 uploads, search, review 5 candidates, invite, export; then a 1–5 questionnaire (help needed, ease, speed, export usable, own videos) | Loop completed, no Blocker or Critical defect; mean score ≥ 4 |

### Detection quality (AT-29)

| KPI (RD v1.4 §4.9) | Target | Evidence available |
|---|---|---|
| Complete clip rate | ≥ 0.85 | 53 held-out videos (Dec 4): 0.79 cooking · 0.87 driving |
| Event recall (fully watched sample) | ≥ 0.85 | To measure on the agreed sample; Dec 4 coverage 0.903 · 0.895 |
| R@IoU 0.5 (also 0.3 and 0.7) | ≥ 0.70 | Dec 4: R@IoU 0.3 = 0.863 · 0.475; IoU 0.5 on the full set to report |
| Precision (accept rate) | Reported | From the customer review in AT-36 |
| Boundary adjustment | Reported | From the customer review in AT-36 |

### Detection engine requirements (AT-30)

| ENG | What is shown | Pass if |
|---|---|---|
| 1 | Engine configuration and model card | Pretrained model used as published, no training |
| 2 | One run with two prompts | Each prompt reported separately |
| 3 | Search on a video with a repeated action | Each occurrence is a candidate |
| 4 | Run metrics of the 10-minute video | Every second covered; gaps reported |
| 5 | Candidate times vs original video | Seconds of the original; alignment recorded |
| 6 | Candidate at the edge of a video | Flagged for review, with the reason |
| 7 | Exported clip and metadata (AT-20) | Cut from the original; margin stored apart |
| 8 | Stored window scores | Raw scores and sampling times kept |
| 9 | Cancel and retry (AT-18) | Finished windows not redone; same event IDs |
| 10 | Model and hardware profiles | Chosen by configuration, no hard-coded device |
| 11 | Engine tests for GPU memory | Retry with fewer frames (down to 4), recorded |
| 12 | VideoJev-4B run with the network off | Run completes; no video leaves the machine |
| 13 | AT-13 | Long video processed window by window |

## 8. Coverage

| Item | Tests |
|---|---|
| DS-1 | AT-04, AT-10 |
| DS-2 | AT-05, AT-10 |
| DS-3 | AT-14 |
| DS-4 | AT-10 |
| DS-5 | AT-13 |
| DS-6 | AT-11 |
| DS-7 | AT-12 |
| PR-1 | AT-04, 14, 15 |
| PR-2 | AT-15 |
| PR-3 | AT-16 |
| PR-4 | AT-04, AT-17 |
| DET-1 | AT-29, AT-31 |
| DET-2 | AT-14, AT-20 |
| DET-3 | AT-14, AT-18 |
| DET-4 | AT-21 |
| DET-5 | AT-14 |
| DET-6 | AT-18 |
| REV-1 | AT-19 |
| REV-2 | AT-20 |
| REV-3 | AT-21 |
| REV-4 | AT-21 |
| REV-5 | AT-22, AT-23 |
| REV-6 | AT-19, AT-20 |
| EXP-1 | AT-04, AT-26 |
| EXP-2 | AT-26 |
| EXP-3 | AT-35 |
| EXP-4 | AT-35 |
| EXP-5 | AT-26 |
| SRCH-1 | AT-35 |
| USR-1 | AT-01 |
| USR-2 | AT-02, AT-04 |
| USR-3 | AT-05 |
| USR-4 | AT-03, AT-05 |
| USR-5 | AT-02, AT-03 |
| USR-6 | AT-06 |
| USR-7 | AT-07 |
| NFR-1 | AT-27 |
| NFR-2 | AT-25 |
| NFR-3 | AT-13, AT-28 |
| NFR-4 | AT-10 |
| NFR-5 | AT-29 |
| NFR-6 | AT-31 |
| NFR-7 | AT-24 |
| NFR-8 | AT-17, AT-32 |
| NFR-9 | AT-18 |
| NFR-10 | AT-33 |
| NFR-11 | AT-02, 06, 34 |
| NFR-12 | AT-01, AT-06 |
| NFR-13 | AT-08, AT-23 |
| NFR-14 | AT-09 |
| ENG-1–13 | AT-30 (+13, 18, 20, 31, 32) |
| US-1 | AT-10–12, 36 |
| US-2 | AT-14–17, 28, 36 |
| US-3 | AT-19–25, 36 |
| US-4 | AT-26, AT-36 |
| US-5 | AT-01–09, 36 |
| US-6 | AT-35 |
| US-7 | AT-35 |

| Group | Items | Functional, review or inspection test | Scope confirmation (AT-35) |
|---|---|---|---|
| Functional requirements (DS, PR, DET, REV, EXP, SRCH, USR) | 36 | 33 | 3 (EXP-3, EXP-4, SRCH-1) |
| Non-functional requirements (NFR) | 14 | 14 | 0 |
| Engine requirements (ENG) | 13 | 13 | 0 |
| User stories (US) | 7 | 5 | 2 (US-6, US-7) |
| Total | 70 | 65 | 5 |

## 9. Automated regression (entry gate)

Results are from 2026-12-19 and must be re-run on the release commit.

| Layer | What it checks | Last result (Dec 19) |
|---|---|---|
| Backend tests | API, roles and security matrix, review, export, auth, jobs | 511 passed, 9 skipped |
| Frontend tests and build | Sessions, review helpers, frames, routes; strict TypeScript | 323 tests; build OK |
| Engine tests | Time base, coverage, fusion, resume, memory, KPI scorer | 97 passed |
| End-to-end smoke | Real video: upload, worker, clips, review, export ZIP | 26 / 26 |
| Browser tests (Chromium) | Two reviewers, outdated save, UX, mobile 390×844 | 4 suites passed |
| Visual check | Every critical screen: errors, overflow, broken images | 14 / 14 checks |
| CI on the release commit | Backend, frontend, code scanning | Green |

## 10. Known deviations

| Requirement | RD v1.4 | Current build | Action |
|---|---|---|---|
| DS-1 | MP4 only | .mov, .m4v, .webm, .mkv also accepted | Restrict, or customer accepts |
| DS-7 | Confirmation, then every search runs on the new videos | Started by hand, one search at a time | Customer accepts, or change |
| USR-4, USR-5 | Dataset Admins invite Annotators and Dataset Admins | Annotators only; fix not merged | Merge before the session |
| USR-5, USR-6 | Invitation and reset links sent by email | Links shared by hand; email not merged | Merge and configure SMTP |
| NFR-14 | Message does not reveal whether the email exists | Only existing accounts report a lock | Fix before the session |
| EXP-2 | Rejected optional, left out by default | Always exported; change not merged | Merge before the session |
| NFR-1, NFR-2 | Chrome, Firefox, Edge; phones | Chromium and emulated phone only | Run AT-25, AT-27 |
| DS-6, PR-3 | Required | Not confirmed by the evidence | Check in the dry run |

## 11. Repeatable execution commands

```powershell
# Build + fast automated gates (repo root, Windows PowerShell)
cd backend; ..\.venv\Scripts\python.exe -m ruff check app tests; ..\.venv\Scripts\python.exe -m pytest -q; cd ..
cd frontend; npm test; npm run build; cd ..
.\.venv\Scripts\python.exe scripts\smoke_e2e.py
node frontend\qa\integration.cjs --beta
node frontend\qa\session2-audit.cjs
```

```bash
# WSL2 engine tests
cd "<repo-root-in-WSL>"
video_grounding/.venv/bin/python -m pytest -q video_grounding/tests
```

Browser QA uses `frontend/qa/browser.cjs` (auto-detects installed Chromium/Chrome; `PLAYWRIGHT_CHROMIUM_EXECUTABLE` override or `ENGINE=chrome` supported). No packages or browsers are downloaded by this plan.

## 12. Defects and sign-off

Every defect gets an ID, reproduction, owner, fix commit and re-test evidence. Executed results belong in the acceptance test report, not in this plan.

Related: [Final MVP Scope and Future Work](FINAL_MVP_SCOPE_AND_FUTURE_WORK.md) · [Benchmark Adapter Evaluation Contract](BENCHMARK_ADAPTER_CONTRACT.md)
