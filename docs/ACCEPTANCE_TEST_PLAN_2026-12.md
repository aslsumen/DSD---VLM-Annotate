# Acceptance Test Plan — VLM Annotate (December 2026)

**Status:** proposed; fixtures, scope decisions and release evidence pending · **Updated:** 2026-12-29 · **Basis:** team Requirements Definition v1.4 and repository working copy [REQUIREMENTS.md](REQUIREMENTS.md)
**Distinct from:** [ACCEPTANCE_TEST_REPORT_2026-12.md](ACCEPTANCE_TEST_REPORT_2026-12.md), the executed developer run.

## 1. Background and references

VLM Annotate finds events described in plain language in video datasets. Acceptance testing shows, with the customer, that the delivered product meets the agreed requirements.

| Reference | Version |
|---|---|
| Requirements Definition (IDs used in this plan) | v1.4, Dec 22 |
| Design Description | v1.4, Dec 22 |
| Customer meetings and emails (CM – CM4, CE, SM) | Oct 30 – Dec 18; source legend in RD. CM4/SM authoritative minutes and subsequent decisions must be supplied by the PO. |
| Developer test plan (automated levels) | v2.0, Dec 19 |
| Executed developer acceptance run | Dec 18–19 |
| Installation and user manuals, export format | Dec 19 |
| Final MVP scope and future work | Dec 19 |

## 2. Test levels

**1 · Automated regression**

- PR CI runs backend migrations, Ruff and backend tests, selected KPI regressions and frontend tests/build; see §9 for separately run checks.
- Team records release-commit results and skips before the session; green PR checks are not customer acceptance.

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
- Public videos only: 3 HD MP4 up to 5 min, 1 extra, 1 .mov, 1 fake file, 20+ short clips, and a repeated-action video with labelled intervals. A 30-minute video is optional/deferred (AT-13); prepare a separate labelled 10-minute fixture for ENG-4, or an approved shorter fixture sufficient to verify full window coverage.
- Chrome, Firefox, Edge on desktop; Android and iPhone

**Restorable fixtures (prepare, verify and snapshot before execution):**

1. `F-auth`: Ada active Administrator; Dora and Dan active Dataset Administrators; Anna and Bruno active Annotators. Use new, unused test addresses for every invitation; never invite existing fixture users. Configure an isolated mailbox and use disposable secrets.
2. `F-data`: Kitchen has Dora and Anna assigned, Driving does not; Warehouse is absent. Kitchen has three ready videos and two completed searches with recorded prompts, configuration, per-video results and IDs. Record expected initial memberships, video/search counts and candidate IDs in the result sheet.
3. `F-review`: a 30 fps constant-frame-rate MP4 with exactly 96 zero-indexed, visibly encoded frames (0–95); the generator/decoder in `backend/tests/frame_media.py` can produce and verify it. Use frame ranges 0–9, 17–17, 40–41 and 90–95, with inclusive displayed endpoints; stored time intervals are half-open, e.g. frames 0–9 are `[0, 10/30)` seconds. Exported clips must decode to exactly those frame numbers. Prepare at least five candidates including one accepted, one rejected and one unreviewed; candidate C has two independent reviewer decisions with different notes and bounds, with the older row updated after the newer row. Record candidate IDs, exact saved values and expected archive counts before each run.
4. `F-jobs`: controlled mock worker/fixture with one finished video and one queued or running video simultaneously; a separate reproducible execution-time failure and an interruptible VideoJev checkpoint case. Record job IDs and checkpoint paths. Do not rely on waiting a fixed duration.
5. `F-scale` and `F-kpi`: 20+ short videos for the list test; separately identify the agreed labelled KPI dataset, ground truth, prompts, model/configuration revisions and expected units. No release KPI result is implied by these fixtures.

Restore the relevant snapshot before each test and each browser run; destructive deletion, membership removal, lockout and password reset use isolated copies. Clear temporary accounts, tokens, exports and media after recording sanitized evidence. Record commit and migration head, auth/email settings, timeout/lockout values, worker and adapter configuration, ffmpeg/ffprobe versions, model weights/revision, GPU/driver/VRAM, network/service availability and browser/device/OS versions. Record unavailable prerequisites as BLOCKED, never as passed.

## 4. Entry and exit criteria, results and severity

**Entry**

- Release commit on main, CI green
- Database at the single migration head
- Instance, accounts and data ready
- Dry run of every procedure done by the team

**Exit**

- Every individually Must requirement has a PASS, or a separately documented limitation explicitly accepted by the customer/authorized release owner. Should/Could items named in January scope require a recorded promotion, deferral or optional disposition before sign-off (RD §9).
- No open Blocker or Critical defect
- Deferrals and KPI interpretation signed
- Evidence stored in docs/evidence

**Results and severity**

- **PASS:** all applicable assertions and evidence meet the approved criteria.
- **FAIL:** an executed assertion or measured threshold is missed. Preserve the observed value and failure.
- **BLOCKED:** a prerequisite or environment is unavailable; no result is inferred.
- **DEFERRED:** explicitly excluded by an authorized scope decision, with decision reference.
- **PASS WITH LIMITATION:** a qualified release disposition for an explicitly accepted limitation; retain the individual FAIL/BLOCKED result and written rationale, scope, approver and follow-up. It is not a measured KPI pass.
- Blocker: data loss, leak, unusable flow
- Critical: security, access, wrong export
- Major: workaround exists · Minor: cosmetic
- Each assertion/requirement, including mixed-priority tests, gets date, tester, build, raw measurement, result, evidence, defect ID and any separate limitation decision. Customer acceptance is recorded independently.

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

"Expected on current build" reflects code/document inspection of `main` at `c3b904c`, not execution. The IDs in this inventory are primary associations; §8 is the canonical complete traceability map. Priorities in mixed tests apply per requirement, not to the entire row.

| ID | Test name | Primary requirements (not the full map) | Priority | Expected on current build |
|---|---|---|---|---|
| AT-01 | Sign in and sign out | USR-1, NFR-12 | Must | Ready |
| AT-02 | Invitation by the Administrator | USR-5, USR-2, NFR-11 | Must | Link flow implemented; customer SMTP delivery unverified |
| AT-03 | Invitation by a Dataset Administrator | USR-4, USR-5 | Should | Deviation: Annotators only |
| AT-04 | Role permissions | USR-2, DS-1, PR-1, PR-4, EXP-1 | Must | Ready |
| AT-05 | Dataset assignment and visibility | USR-3, USR-4, DS-2 | Must | Ready |
| AT-06 | Password reset | USR-6, NFR-11, NFR-12 | Should | Manual link and configurable email implemented; SMTP unverified |
| AT-07 | Deactivation and role change | USR-7 | Should | Ready (Administrator only) |
| AT-08 | Sign-out after inactivity | NFR-13 | Should | Background polling may extend activity; release verification needed |
| AT-09 | Failed sign-in limit | NFR-14 | Should | Neutral lock response implemented (#150); acceptance pending |
| AT-10 | Dataset and HD video upload | DS-1, DS-2, DS-4, NFR-4 | Must | UI MP4-only; API accepts additional formats |
| AT-11 | One dataset per video | DS-6 | Must | Same-name reuse accepted; requirement interpretation open |
| AT-12 | Videos added to a dataset with searches | DS-7 | Should | Deviation: manual per search |
| AT-13 | Long video (30 min) | DS-5, ENG-13 | Could/Should | Deferred validation; separate from NFR-3 |
| AT-14 | Search in the background | DS-3, PR-1, DET-2, DET-3, DET-5 | Must | Ready |
| AT-15 | Several prompts, prompt reuse | PR-1, PR-2 | Must | Limitation: reuse, no edit |
| AT-16 | Prompt title | PR-3 | Could | Automatic and typed titles observed in code; acceptance pending |
| AT-17 | Improve prompt | PR-4, NFR-8 | Could | Ready (Gemini key) |
| AT-18 | Cancel, failure, restart | NFR-9, DET-3, DET-6, ENG-9 | Must/Should | Completed-video retry supported; cross-job checkpoint continuation unproven |
| AT-19 | Candidate preview and playback | REV-1 | Must | Ready |
| AT-20 | Adjust timestamps | REV-2, REV-6, DET-2, ENG-7 | Must | Ready |
| AT-21 | Decisions, progress, score | REV-3, REV-4, DET-4 | Must | Ready |
| AT-22 | Independent annotations | REV-5 | Must | Ready |
| AT-23 | Outdated save refused | REV-5, NFR-13 | Must | Ready |
| AT-24 | One list, status filter, 20+ videos | NFR-7 | Could | Scale not tested |
| AT-25 | Review on a phone | NFR-2 | Could | Emulated phone only |
| AT-26 | Export | EXP-1, EXP-2, EXP-5 | Must | Deviation: negatives always in |
| AT-27 | Desktop browsers | NFR-1 | Must | Chrome only so far |
| AT-28 | Processing time | NFR-3 | Must | Partial evidence |
| AT-29 | Detection quality (KPIs) | NFR-5, DET-1 | Must | Partial evidence |
| AT-30 | Detection engine requirements | ENG-1 to ENG-13 | Must/Should | Evidence review |
| AT-31 | Replaceable model | NFR-6, ENG-10, DET-1 | Should | Ready |
| AT-32 | Data protection | NFR-8, ENG-12 | Must | Approved deployment and service boundaries pending |
| AT-33 | Installation by an outsider | NFR-10 | Must | Not repeated yet |
| AT-34 | Password and link storage | NFR-11 | Must | Ready |
| AT-35 | Scope confirmation | EXP-3, EXP-4, SRCH-1, US-6, US-7 | Could | Deferred |
| AT-36 | End-to-end walkthrough | US-1 to US-5 | Must | Ready |

## 7. Test specifications

| Test | Requirements | Procedure (summary) | Pass if |
|---|---|---|---|
| AT-01 Sign in and sign out | USR-1, NFR-12, US-5 | Open the app without a session; sign in as Ada with email; open a dataset in two tabs; sign out in tab 1; reopen the dataset URL; act in tab 2 | Only the sign-in page before sign-in; email, no username; after sign-out both tabs refused, no data shown |
| AT-02 Invitation by the Administrator | USR-5, USR-2, NFR-11 | Restore F-auth; Ada invites fresh addresses for each role; test short password, accept and reuse. Separately configure SMTP and verify receipt in the test mailbox and acceptance of the emailed link. | Record manual-link function and actual SMTP delivery as separate assertions; role/password/reuse checks pass. Missing SMTP evidence is BLOCKED, not satisfied by manual sharing. |
| AT-03 Invitation by a Dataset Administrator | USR-4, USR-5 | Dora invites fresh Annotator and Dataset Admin addresses; attempts Administrator. | Annotator and Dataset Admin invitations work; Administrator refused. Peer-admin invitation is pending on this baseline. |
| AT-04 Role permissions | USR-2, DS-1, PR-1, PR-4, EXP-1 | With F-auth/F-data test UI and direct protected API, media and export-download requests as Anna, assigned/unassigned Dataset Admin and Ada; repeat after removal and deactivation with existing sessions. Compare protected state before/after denied mutations. | Annotator management operations and nonmember/removed/deactivated access are denied without state change. Dora sees a restricted read-only Users list of Dataset Admins and Annotators, but cannot manage accounts or access Benchmarks; Ada has authorized access. |
| AT-05 Dataset assignment and deletion | USR-3, USR-4, DS-2 | Restore F-data; check memberships and outsider URLs, then remove Anna. On disposable datasets test authorized manager deletion, refusal during active work and stale confirmation; consult deletion concurrency/cleanup regressions. | Access follows membership; removed user's decisions persist. Authorized deletion succeeds only when allowed; active-work and stale-confirmation attempts leave data intact. |
| AT-06 Password reset | USR-6, NFR-11, NFR-12 | Restore F-auth; sign Anna in on two sessions. Separately test Ada's manual reset link and Forgot Password with configured SMTP/test mailbox. Use each link once, retry it, act in both sessions and test old/new passwords. | Record manual-link and actual SMTP delivery separately. Reset works once, rejects reuse, revokes both sessions and old password; unavailable SMTP is BLOCKED for email, not passed by the manual link. |
| AT-07 Deactivation and role change | USR-7 | Restore F-auth; sign Bruno in, deactivate him, use his existing session and try sign-in; reactivate; test Dora's direct management requests. | Existing session and sign-in refused while deactivated; annotations kept; Dataset Admin management requests refused. |
| AT-08 Sign-out after inactivity | NFR-13 | Instance with 120 s limit; Anna edits a candidate without saving, waits 150 s on the Datasets list, clicks; signs in again; control run with a click every 60 s | Message: signed out after inactivity; old session refused; unsaved change offered back; control session stays active; default 2 h |
| AT-09 Failed sign-in limit | NFR-14 | Restore F-auth; record configured window, threshold and block. Exercise failures through threshold for known and unknown emails, correct password during block, expiry and successful login; separately verify counter reset after success/window expiry. Compare status and response bodies. | Configured threshold/block enforced; correct password works after expiry; counters reset as specified; known, unknown and blocked failure responses equivalent. Distinguish the separate route rate limiter. |
| AT-10 Dataset and HD upload | DS-1, DS-2, DS-4, NFR-4, US-1 | Use an empty disposable dataset; upload three ≤5-min MP4s (720p/1080p), a fake MP4, and .mov via UI and direct authorized API. | Valid MP4s ready; fake refused; DS-1 requires non-MP4 refusal on both paths. Record API acceptance as a deviation unless approved otherwise. |
| AT-11 One dataset per video | DS-6 | Restore F-data; upload identical bytes to two datasets with same and different filenames; inspect IDs, associations and search results. | Records/results remain dataset-scoped. Record that same-name upload is accepted; renaming enforcement versus guidance requires an explicit customer decision, not an assumed pass. |
| AT-12 Videos added to a dataset with searches | DS-7, US-1 | Kitchen has two searches; Dora uploads one more video; cancels the confirmation, then confirms; opens each search | Confirmation asked; each search runs on the new video only, same prompt; earlier results kept |
| AT-13 Long video (30 min) | DS-5, ENG-13, NFR-3 | Upload a 30-min MP4; search with mock, then VideoJev-4B on GPU; record time and peak GPU memory | Video ready; search done; candidates within the video; no stop on GPU memory |
| AT-14 Search in the background | DS-3, PR-1, DET-2, DET-3, DET-5, US-2 | Use F-jobs to hold one video pending while another is complete; leave and return, inspect Stages and review completed results. | Status persists, progress visible and completed-video candidates reviewable while pending work exists; record the controlled job states. |
| AT-15 Several prompts, reuse | PR-1, PR-2 | Run a second prompt on Kitchen; from the first search, start a new search with its prompt changed | Searches listed separately with their own candidates; an earlier prompt can be reused and changed |
| AT-16 Prompt title | PR-3 | Run a prompt over 60 characters without title, and one with a typed title; look at lists and review; open the full prompt | Short title (first words or typed); full prompt shown on demand |
| AT-17 Improve prompt | PR-4, NFR-8 | Type a short prompt → Improve prompt → Discard; again with guidance → Apply; run; retry without key or network | Discard keeps the text, Apply replaces it; same event, nothing added; error keeps the prompt; only text sent to Gemini |
| AT-18 Cancel, failure, restart | NFR-9, DET-3, DET-6, ENG-9 | With F-jobs separately cancel queued and running work while a completed video exists; verify retained results, retry, and induce an execution-time failure then restart. For VideoJev interrupt after known windows, record checkpoint paths, retry job ID and actual windows executed. | Record each case separately. Retained completed results, readable failure and restart are distinct from window-level continuation; mark DET-6/ENG-9 checkpoint continuation FAIL or BLOCKED unless actual replacement-job evidence shows finished windows reused and IDs stable. |
| AT-19 Preview and playback | REV-1, US-3 | Open the review; check thumbnails; select a candidate; Play selected interval, Play full context; move before and after | Every row has a thumbnail or a placeholder; full video plays from the start time; interval playback stops at the end |
| AT-20 Adjust timestamps | REV-2, REV-6, DET-2, ENG-7 | On F-review select known numbered frames, including first/last; save bounds, reload and inspect exported clip frame numbers/metadata and stored context margin. Repeat on a source without an exact frame index. | Exact-index playback steps and exported frames match expected bounds; invalid bounds refused; context margin separate. For non-exact index record estimated/unknown alignment rather than claim frame accuracy. KPI's 2 s tolerance is a separate measure. |
| AT-21 Decisions, progress, score | REV-3, REV-4, DET-4 | Accept 1, reject 2, read counter; change 2; Clear decision on 1; filter by status, sort by score | Counter follows each action; decision can be changed; cleared = unreviewed, not rejected; sort by score works |
| AT-22 Independent annotations | REV-5, US-3 | On F-review Anna, Bruno and Ada save distinct verdicts, notes and corrected bounds for C; reload each, clear Anna's, reload all. | Each sees only their own data; Ada has her own decision, no override; Anna's clear leaves Bruno's and Ada's persisted decisions intact. |
| AT-23 Outdated save refused | REV-5, NFR-13, US-3 | Open the same user's existing decision in two tabs; change in A; attempt stale save and, in a fresh repetition, stale clear in B; reload. Reference deterministic first-save and clear/recreate clock regressions. | Both stale mutations refused; winning persisted decision and bounds survive; draft recovery is offered. Record first-save races and version continuity separately as automated evidence. |
| AT-24 One list, 20+ videos | NFR-7, US-3 | Upload 20+ short videos; run one search; open the review; use the status filter | One list with the number of videos; filter works; every candidate reachable; no filter by video |
| AT-25 Review on a phone | NFR-2 | On Chrome for Android and Safari for iPhone: sign in, play a candidate, adjust times, accept | No horizontal scrolling; controls reachable by finger; decision saved |

### Export (AT-26)

| Step | Procedure |
|---|---|
| Preconditions | Restore F-review. Record expected candidate IDs, one accepted, one rejected and one unreviewed, plus C with two annotations: create A before B, then update A last with distinct verdict and bounds. Include two intervals of the same action and record expected counts. |
| 1 | Dora exports OpenLABEL with default options; repeat with rejected only, unreviewed only, and both where available. Record each result independently, including an unavailable option. |
| 2 | Export ActivityNet and THUMOS for the same selected candidates. Inspect `activitynet.json` and `thumos.csv`, plus `openlabel.json`, `manifest.json`, `labels.csv`, README and clips. |
| 3 | Compare C's latest-by-update decision and bounds across all artefacts and its clip; test a review update after job selection and verify a completed archive remains byte-identical after later edits. Record job selection timing. |
| 4 | With a fresh dataset containing no reviewed candidates, try default export; request export/download as an Annotator and unassigned manager. |

Pass if:

- OpenLABEL 1.0.0 JSON in the ZIP; dataset, video, prompt, start, end and status match the interface
- ActivityNet and THUMOS contain the expected count and source-video association; each selected interval has the correct label and start/end in source-relative seconds. Repeated occurrences remain distinct intervals; document their actual representation in each format, without assuming the historical sketch's grouping.
- Rejected and unreviewed are selected independently; rejected default exclusion is currently a deviation (#141), not a pass. Rejected entries are negatives.
- C appears once with two annotations, using A's later update rather than insertion order. Verdict, corrected bounds and clip content agree. Equal timestamps and deterministic ID tie-breaking are checked by automated regressions.
- Check every generated text/JSON/CSV file for reviewer identifiers, names and email addresses, not just the manifest.
- A completed archive remains immutable. Step 4 is refused without disclosing data; denied requests do not create an export.

### Non-functional, platform, scope and end-to-end

| Test | Requirements | Procedure (summary) | Pass if |
|---|---|---|---|
| AT-27 Desktop browsers | NFR-1 | Restore fixtures before running AT-01, AT-14, AT-19, AT-21 and AT-26 in each named desktop browser; record versions. | Same assertions in each; no blocking display problem. |
| AT-28 Processing time | NFR-3, US-2 | On the agreed reference dataset record upload completion, queue/claim, processing, completion and preview availability, plus individual video durations and configuration. | Report queue-inclusive latency separately from job/engine processing seconds and per-video/prompt RTF. Evaluate the 24 h criterion on the approved reference batch; unavailable timings are not zero. |
| AT-29 Detection quality | NFR-5, DET-1 | Use the agreed labelled release dataset and RD §6 definitions. Record dataset/ground truth, model/config and prompt mode revisions, scorer, requested/completed/failed units, missing results, raw counts and evidence location. Compare Admin Benchmarks snapshots/local evidence with the actual run; do not combine historical 53-video, short matched clips and release measurements. | Report pooled and per-domain values, units and sample sizes; compare unrounded values to approved targets. Missing metrics are BLOCKED; measured misses remain FAIL even if a separate limitation is accepted. |
| AT-31 Replaceable model | NFR-6, ENG-10, DET-1 | Same prompt and dataset with mock, Gemini, then VideoJev-4B | Only the model choice changes; review and export unchanged; unavailable model shown as such |
| AT-32 Data protection | NFR-8, ENG-12 | Before any external inference obtain and record approved infrastructure, data and external-service boundary. Inspect local VideoJev (network-off after weights), Gemini detection (video-derived inputs leave the machine) and text-only Gemini prompt improvement separately; review storage, access and retention. | Evidence shows each operation stays within its approved boundary; absent approval or unavailable service is BLOCKED, not assumed approved. |
| AT-33 Installation by an outsider | NFR-10 | A supervisor or the customer installs on a clean machine with the installation manual only, then runs AT-01 | App runs and AT-01 passes without help; time and problems recorded |
| AT-34 Password and link storage | NFR-11 | Inspect sanitized storage and run expiry/single-use regressions separately for invitations (default 48 h) and password resets (30 min); issue multiple reset links then use one, check other links and sessions. | No plaintext passwords/tokens in evidence; expired/used links refused; outstanding reset links and sessions revoked after reset. Record configured invitation lifetime; never store live links. |
| AT-35 Scope confirmation | EXP-3, EXP-4, SRCH-1, US-6, US-7 | PO lists the requirements not delivered and the final scope document | Customer signs each deferral; an item not accepted is a FAIL |
| AT-36 End-to-end walkthrough | US-1 to US-5 | Restore an Administrator fixture with ≥3 videos and ≥5 known reviewable candidates; customer runs sign-in, dataset/upload, search, review, fresh-address invite and export. Afterwards score each of five questions 1 (poor) to 5 (excellent); record each response and arithmetic mean. | Record technical assertions independently of the questionnaire. Completion and no Blocker/Critical defects are mandatory; proposed mean ≥4 is a usability observation unless explicitly approved as an exit criterion. |

### Detection quality (AT-29)

| KPI (repository RD §6; targets proposed pending approval) | Target | Historical evidence, not release acceptance |
|---|---|---|
| Complete clip rate | ≥ 0.85 | 53 held-out videos (Dec 4): 0.79 cooking · 0.87 driving |
| Event recall (fully watched sample) | ≥ 0.85 | To measure on the agreed sample; Dec 4 coverage 0.903 · 0.895 |
| R@IoU 0.5 (also 0.3 and 0.7) | Diagnostic, no target (0.70 target was dropped; any reinstatement requires approved decision) | Dec 4: R@IoU 0.3 = 0.863 · 0.475 |
| Labelled precision / human acceptance rate | Report separately | IoU-matched predictions / predictions versus human accepts / reviewed candidates |
| Ground-truth boundary error / reviewer adjustment | Report separately in seconds | Labelled error is not actual reviewer adjustment |

Coverage is the fraction of labelled events with ≥50% inside one same-prompt candidate, not one-to-one IoU recall. CCR is complete matches divided by one-to-one IoU ≥0.3 matches, with at most 2 s missing at each end. Historical cooking CCR ≈79.2% misses the proposed 85% target; driving coverage must be interpreted with chance coverage and review load. Historical `heldout_bench.py` merges overlapping spans within each prompt; `scripts/benchmark_kpis.py` sums them. Identify which is used; do not compare the two loads as identical.

### Detection engine requirements (AT-30)

| ENG | What is shown | Pass if |
|---|---|---|
| 1 | Engine configuration and model card | Pretrained model used as published, no training |
| 2 | One run with two prompts | Each prompt reported separately |
| 3 | Search on a video with a repeated action | Each occurrence is a candidate |
| 4 | Run metrics on the labelled F-kpi 10-minute fixture (or approved shorter coverage fixture) | Every second covered; gaps reported |
| 5 | Candidate times vs original video | Seconds of the original; alignment recorded |
| 6 | Candidate at the edge of a video | Flagged for review, with the reason |
| 7 | Exported clip and metadata (AT-20) | Cut from the original; margin stored apart |
| 8 | Stored window scores | Raw scores and sampling times kept |
| 9 | Cancel and retry (AT-18) | Finished windows not redone; same event IDs |
| 10 | Model and hardware profiles | Chosen by configuration, no hard-coded device |
| 11 | Engine tests for GPU memory | Retry with fewer frames (down to 4), recorded |
| 12 | VideoJev-4B run with the network off | Run completes; no video leaves the machine |
| 13 | AT-13 | Long video processed window by window |

Record a separate result and evidence for each ENG identifier using the priority in RD §5; ENG-13 and the 30-minute validation are deferred unless explicitly promoted. ENG-9 must not pass merely because completed videos survive a retry.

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
| NFR-3 | AT-28 |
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
| ENG-1 | AT-30 |
| ENG-2 | AT-30 |
| ENG-3 | AT-30 |
| ENG-4 | AT-30 |
| ENG-5 | AT-30 |
| ENG-6 | AT-30 |
| ENG-7 | AT-20, AT-30 |
| ENG-8 | AT-30 |
| ENG-9 | AT-18, AT-30 |
| ENG-10 | AT-30, AT-31 |
| ENG-11 | AT-30 |
| ENG-12 | AT-30, AT-32 |
| ENG-13 | AT-13, AT-30 |
| US-1 | AT-10–12, 36 |
| US-2 | AT-14–18, 28, 36 |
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

These are **planned** links, not execution or satisfaction counts. §6 lists only primary associations for navigation; §8 is the sole complete mapping, including stories and supporting engine tests, so its expanded association count is not comparable to the §6 primary list. For execution, report separately: requirement results (per ID), test assertion results/evidence, and customer acceptance/limitations. AT-35 confirms scope only and does not demonstrate implementation.

## 9. Automated regression (entry gate)

Results are historical, from 2026-12-19 unless noted, and must be re-run on the release commit. The CI workflow at the repository baseline runs backend Ruff/pytest, clean-DB Alembic upgrade/check, selected benchmark KPI regressions (including a Windows subset), and frontend Vitest/build. Code scanning is separate. Full engine, real GPU, browser, physical-device, SMTP and external-service checks require separately provisioned environments.

| Layer | What it checks | Last result (Dec 19) |
|---|---|---|
| Backend tests | API, roles and security matrix, review, export, auth, jobs | 511 passed, 9 skipped |
| Frontend tests and build | Sessions, review helpers, frames, routes; strict TypeScript | 323 tests; build OK |
| Engine tests | Time base, coverage, fusion, resume, memory, KPI scorer | 97 passed |
| End-to-end smoke | Real video: upload, worker, clips, review, export ZIP | 26 / 26 |
| Browser tests (Chromium) | Two reviewers, outdated save, UX, mobile 390×844 | 4 suites passed |
| Visual check | Every critical screen: errors, overflow, broken images | 14 / 14 checks |
| CI on the release commit | Backend, frontend, code scanning | Not yet recorded; link release-commit runs, versions, failures and skips |

Deterministic evidence can supplement customer procedures: `test_review_ownership.py` and `test_independent_annotations.py` (first saves, stale writes and clear/recreate clocks); `test_auth_refresh_reset.py` (single-use token races); `test_user_management.py` and `test_dataset_authz.py` (revocation and authorization); `test_dataset_delete.py` (stale confirmation and cleanup); `test_searches.py` (duplicate scheduling and concurrent transitions); `test_export_formats.py` and export/review tests (formats and consolidation). Record exact commands, commit, test names, results and skips; historical tests do not automatically pass the release.

## 10. Known deviations

| Requirement | RD v1.4 | Current build | Action |
|---|---|---|---|
| DS-1 | MP4 only | UI restricts MP4; API also accepts other containers | Restrict API, or obtain approved scope change |
| DS-6 | Re-upload under another name | Separate records created even for identical filename/bytes | Confirm whether renaming must be enforced; retest |
| DS-7 | Confirmation, then every search runs on the new videos | Per-search manual extension preserves configuration/results; no automatic confirmation or all-search extension | Customer accepts limitation, or change |
| DET-6, ENG-9 | Retry continues saved inference progress | Replacement jobs use different job-local checkpoint directories | Demonstrate continuation or record failure/limitation |
| USR-4, USR-5 | Dataset Admins invite Annotators and Dataset Admins | Annotators only; fix not merged | Merge before the session |
| USR-5, USR-6 | Invitation and reset links sent by email | Transport merged but disabled until configured; actual customer SMTP unverified | Configure and test actual mailbox delivery separately from manual links |
| NFR-13 | Inactivity logout without silent draft loss | Background requests can count as activity; release screen-by-screen evidence missing | Verify polling screens and draft recovery |
| NFR-14 | Message does not reveal whether the email exists | Neutral response implemented in #150 | Test configured threshold, reset and expiry on release build |
| EXP-2 | Rejected optional, left out by default | Always exported; change not merged | Merge before the session |
| NFR-1, NFR-2 | Chrome, Firefox, Edge; phones | Chromium and emulated phone only | Run AT-25, AT-27 |
| PR-3 | Automatic or manually typed title | Both exist by inspection; acceptance not run | Check in the dry run |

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
