# Frontend review integrity — 10 December 2026

Judith confirmed reversible decisions, candidate-level ownership, scoped overrides, latest-only export, handling of unowned decisions and full-name display. The finality and video-wide ownership expectations in earlier dated reports describe earlier builds. [PO confirmation](https://github.com/aslsumen/DSD---VLM-Annotate/pull/91#issuecomment-7571246477)

| Requirement | Beta behavior |
|---|---|
| REV-3 | Authorized reviewers can change the verdict, interval or note and clear a decision. Reviewed mutations carry the version from the selected candidate. |
| Revised REV-5 | An annotator can review another candidate on the same video. An authorized override transfers ownership. The original owner’s rejected draft remains available for inspection. |
| Conflict recovery | The UI keeps the draft on 403, 409 and 412. Inspecting the new version, reapplying local fields and submitting a mutation are separate user actions. |
| First save | After observing absence the UI sends `If-None-Match: *`. The winner receives 200 and an ETag. A competing authorized editor receives 412. A competing annotator receives 403 with the owner. Both losers preserve their drafts. |

The browser checks use disposable authenticated datasets and API readback. [Commands and observed results, including the historical headerless reproduction and the #94 follow-up](evidence/frontend-review-integrity-20261210.txt)

# OBS-001 frontend dependency remediation — 9 December 2026

After merging `origin/main` at `f882588` into the OBS-001 branch, Vitest and `@vitest/mocker` moved from 3.2.7 to 4.1.12. The installed tree no longer contains `tinypool` (previously 1.1.1). This addresses the affected versions in Dependabot alerts #1–#5 locally. GitHub alert closure is pending a Dependabot scan of the updated default branch.

The full npm audit dropped from two critical and one moderate finding to zero. The production-only audit remained at zero. A clean `npm ci` passed with Node 22.23.2 and npm 10.9.8. All 176 tests across 12 files passed, followed by successful TypeScript and Vite 7.3.7 production build checks. Earlier OBS-001 entries below record prior builds.

# Dataset UI update — 9 December 2026

| Item | Status |
|---|---|
| USR-3 · Membership UI | **Implemented.** List, add, invite and remove, for the roles the API allows. |
| QA-002 · Thumbnails | **Implemented** with the server thumbnail route and a time fallback. Retail Safari and mobile not checked. |
| Queues past 1,000 candidates | **Fixed**: every candidate is listed through `offset` paging. |
| Password reset / refresh UI | **Blocked** until the API is merged. |

214 frontend unit tests and the build pass after the review rounds and the PR #90 review (dialog focus, canceled thumbnails; overlapping pages and failing rereads, Administrator removal wording, reviewer lookup, unknown total, reads of more than two pages that reach the last page, a "loaded" count whenever the list changed, even when a page then fails). Chromium and WebKit: dataset UI, review UX and session recovery pass; one earlier WebKit integration run of four timed out (see evidence). [Evidence](evidence/beta-dataset-ui-20261209.txt)

# Dataset UI update — 7 December 2026

| Item | Status |
|---|---|
| QA-002 · Thumbnails | **Implemented**, with fallback. Retail Safari and mobile not checked. |
| USR-3 · Membership UI | **Partly implemented.** List, add and invite work for the roles the API allows. Removal is blocked: no API route. |
| Users page copy | **Fixed.** |
| Queues past 1,000 candidates | **Mitigated** per review status; a server `offset` is still needed beyond 1,000 per status. |
| Password reset / refresh UI | **Blocked** until the API is merged. |

161 frontend unit tests passed; Chromium and WebKit browser suites passed apart from the failures already present on `main`. Firefox did not run. [Evidence](evidence/beta-dataset-ui-20261207.txt)

8 December, after the PR #79 review: stale verdicts after **Load more** and the loss of the first page on a failed supplemental request are fixed; REV-1 stays partial because preview playback extends beyond the candidate interval. 176 unit tests passed. [Evidence](evidence/beta-dataset-ui-20261208.txt)

Later sections that list these items as open describe the 3–5 December baselines.

# Current review behavior — 5 December 2026

Decisions are reversible. The current reviewer can update or clear a verdict. Historical finality expectations below applied to the earlier build. Cross-reviewer overwrite protection remains open in #68. The Firefox regression checks that clip and full video play by URL through the media cookie, without Blob downloads.

On the local PR branch with main at fa8525c, all 105 frontend unit tests and the production build passed. Chromium passed the browser suite and focused review UX checks, including changing and restoring a saved note. Native Firefox 161.0.1 passed reviewer regressions through cache reuse, revocation and account replacement. Chromium Beta passed immediate interval validation and still reported two successful concurrent verdicts (#68). Backend pytest reported 221 passed, one known macOS storage failure (#55) and one skipped live Gemini test (no key).

# Frontend dataset migration · Beta QA · 3 December 2026

## Export and Safari acceptance update

PR #75 implemented native dataset export. Corrected clip recutting and full
export acceptance remain open. The earlier export-blocked entries below
describe their historical baselines. OBS-001 remains open.

The tester passed all four focused Safari checks on the combined build at
`eda4681`. Reauthentication restored candidate #2 and its draft. The review
filter reset to All. Account replacement cleared the outgoing draft and
protected playback worked. The Annotator verified filtered successor selection
under existing reviewer ownership rules. [Manual observations](evidence/frontend-review-ux-20261203.txt)

## Verification after PR #74

Both local changesets now start at merged main `eda4681`. Security alone passed
115 frontend tests, UX alone passed 103 and the combined checkout passed 116.
TypeScript and the production build passed in each. Focused Chromium on the
combined checkout verified cache reuse and cleanup, account replacement,
expiry recovery, filtered candidate selection, the upload guard, preview
bounds and partial cancellation. Two focused backend search tests passed.
The ten manual Safari results below apply to the earlier build. OBS-001 and
the listed backend dependencies remain open. [Reconciled evidence](evidence/frontend-review-ux-20261203.txt)

## Local frontend follow-up for the December 4 demo

The original PR #73 results below describe the published migration. The original UX verification
used `fc8dc95`. Its focused Chromium checks cover
immediate interval errors and disabled verdicts (QA-003), explicit logout and
verified account replacement (QA-006), and same-user recovery after expiry or
token replacement. Corrections can extend beyond the stored proposal preview.
The player identifies its interval, and the full source seeks to the saved
annotation (QA-005). The legacy exported clip still contains proposal bytes.

The same checks exercise the timeline legend in both themes, upload guidance
(QA-001), Users and Forgot Password guidance, and cancellation with partial
results. The search detail can distinguish canceled jobs from worker failures.
History has only a combined count. For the demo, use preassigned accounts and
one reviewer per video (historical expectation, superseded by candidate-level REV-5). Membership management, server review finality (#68),
native dataset export (#69), and candidate thumbnails (QA-002) remain open on
the frontend side; the backend half of membership revocation, dataset export and
thumbnails landed on 2026-12-08.
[Local verification](evidence/frontend-review-ux-20261203.txt)

### Manual Safari acceptance, combined build

Manual Safari acceptance of the combined build, reported by the tester on December 3. All ten areas passed. The tester observed no new functional regressions.

1. QA-006: logout and account switching returned to Datasets and respected dataset isolation.
2. QA-003: invalid timestamps showed immediate feedback and disabled verdict buttons.
3. Same-user reauthentication restored the selected candidate, edited timestamps and unsaved note.
4. QA-005: the proposal preview and saved annotation were distinguishable.
5. Timeline legends were readable in both light and dark modes.
6. Cancellation left one completed video, two canceled videos and six accessible candidates. No inappropriate retry action appeared.
7. QA-001: upload guidance described the validated profile accurately.
8. Users displayed accurate membership guidance and role restrictions.
9. Forgot Password displayed the corrected recovery guidance.
10. Both protected full-video and proposal-preview playback worked.

Automated tests separately establish zero network requests for rejected media destinations and keyboard prevention of invalid submissions.

OBS-001 remains open. The previous dependency audit counts are historical. The Beta dependencies and original acceptance evidence below still apply.

## Published migration baseline

**READY for publication for team review. NOT READY for Beta release.** The contributor completed manual acceptance in native Safari on 3 December 2026. Manual and automated evidence supports the corrected candidate filter and legacy bookmark behavior. The extended harness still exits nonzero for delayed invalid-interval feedback (QA-003) and concurrent decision overwrites allowed by the current backend, which violate REV-3. Server-enforced review finality and native export remain mandatory Beta gaps.

The implementation log records the review before the fixes, the removed capabilities, team workflow and dependencies. This assessment applies to the uncommitted branch at cefe275. Acceptance criteria come from Requirements Definition v1.2 §§4–6, Design Description v1.2 §§4–6 (particularly review ownership and §6.1.11), and the November 30 QA report at 958e119. The prior temporary output files were unavailable after interruption. Prior observations were recovered from the session record and repository evidence. The final output below comes directly from fresh runs against the corrected frontend. [Review checkpoint](IMPLEMENTATION_LOG.md#2026-12-03--beta-verification-and-review-checkpoint) · [Final machine output](evidence/frontend-dataset-search-beta-20261203.txt) · [Earlier baseline](evidence/frontend-dataset-search-20261202.txt)

## Final compatibility results

| Runtime on macOS ARM64 | Automated integration and session scenarios | Automated QA-004 and bookmark | Other results |
|---|---|---|---|
| Playwright Chromium 151.0.7922.34 | PASS | PASS | FAIL QA-003 and concurrent finality. PASS scale, restart and cleanup |
| Google Chrome 158.0.8127.89, official chrome channel | PASS | PASS | FAIL same two checks |
| Playwright WebKit 26.5 | PASS | PASS | FAIL same two checks |
| Playwright Firefox 153.0, rev 1538 | BLOCKED | BLOCKED | Browser launch timed out in two locations. macOS denied the child-process sandbox extension |
| Microsoft Edge 158.0.4370.45, official msedge channel | PASS | PASS | FAIL QA-003 and concurrent finality |
| Installed Firefox 161.0.1, Mozilla geckodriver | PASS native manager and reviewer workflows | PASS bookmark and empty-filter shortcut | Search cancel, failed-job retry, lost-response replay, cross-tab recovery and media cleanup also PASS |
| Native Safari 27.2 | BLOCKED at WebDriver session creation | NOT RUN | Manual acceptance PASS for the reported workflows, including filters and legacy bookmarks |

To reproduce the core browser matrix from `frontend/` after installing the dependencies in the [frontend README](../frontend/README.md), run:

```sh
npm test
npm run build
node qa/matrix.cjs chromium webkit chrome msedge
```

The extended acceptance runs can exit nonzero for the two known failures. The session-only suite used the recovered passing runs. Real-API integration and the affected acceptance scenarios ran again after the corrections. The matrix runner selects each engine explicitly. From frontend, run `npm run test:beta` for all targets or, after the production build, `node qa/matrix.cjs chrome` for one. The Chromium scale case uses several GB of temporary storage. The browser integration fixture migrates isolated SQLite databases, issues real test credentials, generates MP4s and starts the API and worker. The separate session-only suite injects API responses to exercise timing failures. [Launcher](../frontend/qa/browser.cjs) · [Matrix runner](../frontend/qa/matrix.cjs) · [Fixtures](../frontend/qa/integration.cjs)

## Requirements coverage matrix

“Three browsers” means Chromium, official Chrome and WebKit above. Each status applies to the scenario in its row. Browser results use mock detections with real media probing, playback and export where supported.

| Requirement ID | Scenario | Test type | Existing or new | Environment | Expected | Actual | Evidence | Remaining limitation |
|---|---|---|---|---|---|---|---|---|
| USR-1/2/4, NFR-12/13 | Sign-in, expiration, logout, offline heartbeat, account replacement | Unit + browser + API | Existing, migrated | Three browsers, SQLite | Recover same user, clear other user's drafts, reject revoked token | PASS | [Session](../frontend/src/lib/sessionLifecycle.test.ts), [real API](../frontend/qa/integration.cjs), [logout](../backend/tests/test_auth.py) | Expiry accelerated |
| USR-2/3, DS-6 | Admin global access, dataset admin scoped management, annotator assigned review, nonmember direct reads/writes/media | API + UI | Existing, migrated | Auth-required SQLite, three browsers | Refuse outsiders and annotator management. Keep shared project routes separated | PASS | [Authorization tests](../backend/tests/test_dataset_authz.py), [dataset lifecycle](../frontend/qa/integration.cjs) | Membership enforcement covers native data. Assignment UX has separate gaps |
| USR-3/5, US-5 | Assign multiple users, invite or assign another dataset administrator | Contract and source | Existing | FastAPI/UI | Support the v1.2 role and assignment workflows | FAIL | [Membership](../backend/app/api/datasets.py), [invitations](../backend/app/api/auth.py) | Dataset managers restricted to annotator targets. Bulk and user-side assignment and email delivery need acceptance |
| NFR-11 | Invitation reuse and expiry, stored password | API + source | Existing | SQLite | Single-use invitation, 48h expiry, stored hash | PASS reuse and hash implementation. NOT TESTED expired invitation boundary in this run | [API tests](../backend/tests/test_auth.py), [auth](../backend/app/api/auth.py) | Separate expiry acceptance needed |
| DS-1/2/3/4/6, NFR-4 | Create, select, multi-upload and search three five-minute HD MP4s | Browser + worker | Existing + new scale | Chromium, two 720p and one 1080p | All accepted, probed and processed | PASS | [Scale test](../frontend/qa/beta.cjs) | Synthetic repeated image sequence |
| PR-1, DET-2/3, PR #52 | Multiple prompts, lost launch response, replay, cancel, eligible retry, serialized polling, aggregate and per-video progress | UI + unit + API | Existing, migrated | Three browsers, SQLite | Same key and single search on replay. Retry only failed jobs. No overlapping refresh | PASS | [Integration](../frontend/qa/integration.cjs), [polling](../frontend/src/lib/polling.test.ts), [search API](../backend/tests/test_searches.py) | Deterministic failed-job fixture. API suite separately exercises worker failure |
| ENG-9, NFR-9 | Worker exits after one job, backend restarts, second worker drains | Process + browser | New plus existing crash/lease tests | Chromium, real processes | Retain 1 done/19 queued, finish all 20 | PASS | [Scale](../frontend/qa/beta.cjs), [reconciliation](../backend/tests/test_searches.py) | Graceful process boundary. Abrupt interruption tested through simulated database/lease states |
| NFR-7, REV-4 | 20-video combined queue and status counts | Browser + unit | New + existing | Chromium | One list across videos, no video selector, correct filtered counts | PASS 94 candidates from 20 sources | [Scale](../frontend/qa/beta.cjs), [counts](../frontend/src/lib/search.test.ts) | Browser scale checked Accepted/Unreviewed. API caps each search at 1,000 |
| REV-1/2, PR #56 | Select source/clip, seek, correct bounds, save draft through expiry/503, reload | Browser + SQLite | Existing, migrated | Three browsers | Correct player, precise final interval, same-user draft restored and cross-user drafts discarded | PASS | [Integration](../frontend/qa/integration.cjs), [bounds](../frontend/src/lib/reviewBounds.test.ts) | Thumbnail gap below |
| REV-1, NFR-8 | Rapid switching, cancellation and memory | Instrumented real browser | New | Chromium | Abort superseded GET, revoke all object URLs | PASS 7 created/7 revoked, zero live Blob bytes after exit (historical: measured on the Blob player, which streaming playback replaced; the scale check now asserts 206 Range responses instead) | [Scale trace](evidence/frontend-dataset-search-beta-20261203.txt) | Peak 482,199,664 live bytes. Aggregate RSS 290,000 → 627,616 → 731,760 → 724,896 KiB. No sustained heap profile |
| NFR-7, REV-3 | Hidden candidate and empty filter, buttons and shortcut | Browser + API readback | New | Three browsers | Zero decisions while no row matches | PASS zero PUTs, zero persisted decisions | [Regression](../frontend/qa/beta.cjs), [selection](../frontend/src/pages/ReviewPage.tsx) | Original Safari post-click clock observation remains unconfirmed |
| DS-3, USR-3 | Old bookmark with colliding IDs | Router unit + browser | New | Three browsers | Open dataset selection. Native links keep working | PASS | [Router tests](../frontend/src/lib/router.test.ts), [collision fixture](../frontend/qa/beta.cjs) | Old bookmarks require reselection |
| REV-2 | Invalid intervals | Browser + unit | Existing + new | Three browsers | Prevent invalid write and immediately show error | PASS invalid PUT prevention. FAIL immediate feedback and disabled decisions | [Interval cases](../frontend/qa/integration.cjs), [before-submit test](../frontend/qa/beta.cjs) | Non-blocking UX defect |
| REV-3/5 | Concurrent final decisions and one reviewer per video (historical, before revised REV-5) | API race + source | New | Two authenticated actors, SQLite | Exactly one writer, conflict for other | FAIL both returned 200. Later verdict persisted | [Race](../frontend/qa/beta.cjs), [upsert](../backend/app/api/candidates.py) | External #68. Client infers owner within current search |
| EXP-1, US-4 | Native dataset export and safe unavailable state | Browser + contract | Migrated | Three browsers | Manager sees availability truthfully, annotator denied, native reviewed JSON deliverable | PASS notice/role guard. BLOCKED native export | [Export](../frontend/src/pages/ExportPage.tsx), [integration](../frontend/qa/integration.cjs) | External #69 |
| EXP-1/2, ENG-7 | Legacy project ZIP, schemas, final bounds, clip identity | Browser fixture + ZIP inspection | Existing + extended | Three browsers, mock worker, real FFmpeg | Valid JSON and reviewed timestamps, adjusted clip matches final bounds | PASS metadata. FAIL clip recut | [ZIP verifier](../frontend/qa/verify-openlabel.py), [export tests](../backend/tests/test_export_openlabel.py) | Preview 0–3.941 s vs final 0.137–1.843 s. Archive bytes match proposal preview |
| NFR-1 | Desktop release compatibility | Browser | Extended harness | See compatibility table | Chrome, Firefox and Edge acceptance | BLOCKED full sign-off | [Machine output](evidence/frontend-dataset-search-beta-20261203.txt) | Essential desktop workflows passed in retail Chrome, Edge and Firefox. Native Safari was exercised manually. Safari WebDriver timed out. Firefox has narrower timing and export coverage |
| DET-1, ENG-1–7/9/12, NFR-3/5 | Real zero-shot detection, reference runtime, source-relative timing, repeated events, offline operation and held-out quality | Engine unit/replay + reference acceptance | Existing | CPU synthetic | Satisfy engine contract and measure real data | PASS executed synthetic checks. NOT TESTED real inference, reference time or KPIs | [Engine suites](../video_grounding/tests) | 39 passed, ten skipped including nine missing FFmpeg/ffprobe checks and one torch module. Customer set/GPU required for performance claims |
| NFR-8/10 | Customer-approved storage and independent clean install | Deployment acceptance | External | Target deployment | Approval and clean install by independent user | NOT TESTED | [Installation manual](INSTALLATION_MANUAL.md) | Local browser suite cannot certify deployment |

**Outstanding mandatory Beta acceptance** includes representative thumbnails, cross-search ownership and immutable writes, complete user assignment/invitation, native JSON export and large searches exceeding the API cap, reference model quality/runtime and deployment sign-off. **Optional or lower-priority** work includes mobile review, longer videos, negative-sample policy, prompt editing, prolonged memory profiling and incremental search extension (DS-7, Should, also appears in US-1). Check adjusted clip delivery with Product before offering training media.

## November 30 QA reassessment

| Item | Status | Impact and responsible area |
|---|---|---|
| QA-001 | Still reproducible | Frontend guidance promises HD while all 17 sub-HD files uploaded. Frontend/backend to align wording and ingest policy |
| QA-002 | Blocked by another component | Candidate cards use timestamps. REV-1 needs protected representative frames and frontend rendering |
| QA-003 | Still reproducible | Invalid inputs stop the save, but inline feedback appears after the attempt. Frontend follow-up |
| QA-004 | Resolved | No hidden decision persisted after the fix in automated runs. December 3 manual Safari confirmed empty and populated filters and seeking to corrected timestamps |
| QA-005 | Still reproducible | Legacy ZIP uses proposal clip bytes with reviewed metadata. Manual Safari also showed that in-app Clip mode retains a proposal preview after correction. Native export still awaits #69 |
| OBS-001 | Still reproducible | Recovered full npm audit reported two critical and one moderate development findings, production-only zero. Re-run full and production-only audits, triage the development advisories and verify the resulting tooling update |
| OBS-002 | Pending a product decision | Legacy manifest and CSV include the note, OpenLABEL omits it. Native export awaits its contract |
| OBS-003 | Still reproducible | Registry eligibility can show VideoJev without a worker readiness check. Actual GPU worker readiness is unconfirmed. Define a backend/ML readiness signal and align the UI with worker and model availability |

## Manual Safari acceptance · 3 December 2026

**Source:** The contributor’s firsthand results from the local native Safari session on the uncommitted migration. These are tester-reported observations. Automated evidence comes from separate fixtures. The manual run produced **117 candidates across four searches**. One 20-video dataset was processed successfully, and **69 candidates** were reviewed in one combined multi-video list. The separate automated Chromium fixture produced 94 candidates.

| Area | Manually verified |
|---|---|
| Authentication and isolation | Signed in with Administrator, Dataset Administrator and Annotator. Created datasets and confirmed they persisted. Checked dataset isolation and denial through a direct URL. |
| Upload and processing | Uploaded multiple videos, including three five-minute HD files. Ran multiple independent searches within one dataset and checked aggregate and per-video progress. Canceled processing and retained partial results. Processed a dataset containing 20 videos. |
| Review navigation | Reviewed the 69-candidate list and switched candidates rapidly without noticeable problems. Verified empty and populated filter synchronization (QA-004), legacy bookmark collision prevention, and Accept/Reject keyboard shortcuts. |
| Review editing and persistence | Verified frontend finality, timeline dragging, numeric timestamp input, timestamp reset and invalid-interval rejection. Saved corrected bounds and notes, refreshed, and confirmed both persisted. The full source video sought to the corrected timestamp. |
| Role workflows and usability | Verified annotator review and displayed reviewer attribution, role-based export restrictions, access to the Users list and invitation form, and dark mode usability. |

**Manual coverage limits.** Invitation delivery and empty dataset name validation were unconfirmed. The session did not establish server-side finality, deterministic media cancellation or memory behavior, or real VLM quality. Separate automated suites cover cross-tab draft isolation, failure injection and media cleanup. The manual logout navigation finding below concerns the retained route after explicit sign-out and a different login.

## December 3 findings and follow-ups

Checked both November 30 QA PDFs, the repository QA records, and GitHub issue search for `QA-006`. The two PDFs use QA-001–QA-005 and OBS-001–OBS-003. The existing IDs retain their meanings. No prior QA-006 use was found in the records checked, so it remains a **provisional** label for the logout navigation finding. The other new observations retain descriptive names without allocating more IDs.

| ID or observation | Status and disposition |
|---|---|
| QA-001 · Upload guidance | **Open, copy/policy.** The stated resolutions are narrower than supported uploads. Align the upload guidance with the agreed ingest contract. |
| QA-002 · Thumbnails | **Open, frontend only (backend done 2026-12-08).** `GET /api/v1/candidates/{id}/thumbnail` returns one JPEG frame from the middle of the candidate interval, extracted per request and never stored (a file under `clips/` would be swept as an orphan), and it is authorized like every other candidate route. REV-1 still needs the review grid to call it with a time-label fallback, and `fetchMedia`'s URL allowlist must accept the new path first. |
| QA-003 · Interval validation feedback | **Open, frontend UX.** Invalid intervals cannot be submitted. Feedback first appears on a decision attempt. Surface it at edit time and keep the save guard. |
| QA-004 · Filter synchronization | **Resolved.** Manual Safari confirmed that detail and selection follow the empty and populated filters. Automated regression evidence also covers hidden decision prevention. |
| QA-005 · Proposal preview and reviewed bounds | **Open, clarify media semantics.** In manual Safari, correcting a candidate from **24.776–62.312 s** to **30–45 s** left an approximately **39-second** Clip preview. Full-video seeking followed the correction. Clip mode presents the stored proposal preview. Corrected bounds describe the final annotation. Label that distinction and agree how to provide a final reviewed clip. The manual check concerns the in-app player. Existing legacy ZIP evidence separately shows proposal bytes alongside corrected metadata. |
| QA-006 (provisional) · Route retained after account switch | **Open, non-blocking navigation UX.** As Administrator, open a private dataset, explicitly sign out and sign in as an Annotator without membership. The previous dataset route is retained and displays `DATASET_NOT_FOUND`. Authorization correctly denies access. Start a fresh account at the Datasets Workspace after explicit logout, while preserving return-to-route and draft recovery for the same user after session expiry. Add regressions for both paths. |
| Timeline colors | **Open, UX.** Add a small text legend for the timeline colors. |
| Cancelled processing summary | **Open, status UX.** The summary may report failed while the job was cancelled and completed results remain. Present cancellation distinctly when job status or the backend cancellation reason supports it. |
| Users page and membership | **Open, USR-3.** Correct the stale message about dataset availability. Dataset-scoped membership exists in the backend. The frontend still needs membership management. The visible Users list and invitation form were verified separately. |
| Unsaved bounds across ordinary refresh | **Optional UX.** Refreshing clears unsaved timestamp edits. Saved edits and notes survived refresh, and the same-user session-expiry recovery has separate automated coverage. No confirmed requirement violation for ordinary refresh. |

The manual Clip observation follows the stored preview path, and the route observation is consistent with the sign-out handler leaving the current hash available to the route guard. The Users page copy is stale relative to the dataset membership endpoints. [Review media](../frontend/src/pages/ReviewPage.tsx) · [Session handling](../frontend/src/lib/session.tsx) · [Route guard](../frontend/src/App.tsx) · [Users page](../frontend/src/pages/UsersPage.tsx) · [Membership API](../backend/app/api/datasets.py)

### Continuous integration follow-up

The tracked tree has no project-controlled CI workflow for these suites. The evidence here comes from local runs. Add a dedicated CI change with a repeatable frontend unit and production-build check and backend pytest/Ruff checks. Triage the known backend baseline failures before treating those checks as merge gates. Add an isolated mock browser smoke with retained logs once the fixtures are stable in CI. Keep native Safari and real VLM validation visible as separate acceptance work.

### Remaining Beta dependencies

- **Review integrity.** Server-enforced final decisions and video-wide reviewer ownership. The UI made saved decisions read-only during manual acceptance. In the API race, the current backend returned HTTP 200 to both writers and overwrote the first decision, violating REV-3. [Issue #68](https://github.com/aslsumen/DSD---VLM-Annotate/issues/68)
- **Exports.** Dataset-scoped OpenLABEL export and agreement on the intended reviewed-clip output. The manual result verifies export restrictions. [Issue #69](https://github.com/aslsumen/DSD---VLM-Annotate/issues/69)
- **Dataset membership and remaining mandatory acceptance.** Complete frontend membership management (USR-3), invitation and account acceptance, representative thumbnails (REV-1), large review queues beyond the API cap, real VLM quality and runtime validation, and deployment sign-off. See the [requirements coverage matrix](#requirements-coverage-matrix).

## Manual acceptance checklist

Reusable checklist for subsequent runs. The December 3 Safari results above list what the tester exercised. Record browser name/version, dataset, search and candidate for any failure.

- [ ] In retail Chrome, Firefox and Edge, sign in as administrator, create two datasets, assign one to a dataset administrator and one annotator. Verify listing and access for all three roles, including direct links and protected source/clip reads as a nonmember.
- [ ] As dataset administrator, upload three five-minute HD videos. Start a mock search, interrupt a launch response, retry and confirm one search. Observe per-video and aggregate progress, cancel queued work and retry an eligible failed video.
- [ ] Open a pre-cutover bookmark and confirm dataset selection. Open a freshly copied native review link and confirm dataset, prompt and source.
- [ ] With an unreviewed candidate selected, switch to an empty Accepted filter. Try both verdict shortcuts and buttons. Verify zero annotation requests. Repeat with a populated filter and verify the selected row, detail, source clock and saved candidate agree.
- [ ] Enter reversed bounds, attempt both decisions, then correct them. Expire the test session with an unsaved note. Sign back in as the same user and verify recovery. Replace the account in a second tab and check the prior note is absent.
- [ ] On a 20-video search, rapidly switch full videos and clips under network throttling. Verify obsolete requests cancel, the final source seeks correctly, the four filter counts agree, and leaving review stops playback.
- [ ] On a disposable candidate, have two authorized reviewers submit competing decisions. Record both responses. Managers should see the dataset export availability notice and annotators should be refused export.

### Installed-browser follow-up

Edge used the full existing browser matrix. Firefox used the same authenticated disposable API, worker and MP4 fixtures through W3C WebDriver. SafariDriver 27.2 refused startup before session creation. Its system enable command requested administrator authentication. The manual server on port 18765 served JavaScript byte-identical to a fresh build of the uncommitted workspace. Its API and worker held the dedicated manual.db open. Apple Events permission denied inspection of the pre-existing Safari tab. [Retail browser output](evidence/retail-browsers-20261203.txt)

### Native WebDriver verification after administrator enablement

Safari 27.2 accepted POST /session under the active console user. Three attempts timed out connecting to Safari, including a GUI-context run with diagnostics (HTTP 500 after 30 seconds). No native Safari application assertions ran. Firefox 161.0.1 passed manager isolation, dataset creation, two-file upload, search, partial and final progress, multi-video review, clip and source playback, empty-filter shortcut, real session expiry, same-user draft restoration, persisted decision and annotator export restriction. Edge retains wider coverage for interrupted requests, cross-tab recovery, cancellation/retry and ZIP validation. The manager assertion waits for the loaded empty dataset list before checking isolation. Both workflows used disposable databases and storage. [Native driver output](evidence/native-webdriver-20261203.txt)


### Installed Firefox integration and regression follow-up

Firefox 161.0.1 passed the six requested scenarios using real Firefox UI actions and the disposable API. The harness rejected the first launch response in browser JavaScript after the API accepted it, checked that the retry reused the key and found one search in backend history. It canceled the search and seeded one failed job using the existing fixture approach. Retry replaced only that job and the worker produced partial results. A single rejected heartbeat fetch reproduced a temporary network interruption. Retry restored the same user's draft. A second tab signed out and signed in under a different account. The previous draft was absent. A held clip fetch observed the app's AbortSignal on source change, and every instrumented object URL was revoked on exit.

Chrome and Edge still have wider coverage of pending-save and pending-upload timing, exact invalid-interval cases, and legacy ZIP/OpenLABEL output. Firefox fault injection runs at the fetch boundary, so it verifies application recovery and cleanup without simulating an operating-system outage or measuring transport bytes. No Firefox-specific application failure was observed. An initial harness run mistook the upload progress text for the stored video row. The harness now waits for the row before starting a search. [Firefox regression output](evidence/firefox-regressions-20261203.txt)

With geckodriver running on port 18685, run from `frontend/`. Set `FIREFOX_BINARY` locally to the installed Firefox executable to select the same binary used for the recorded run. If it is unset, geckodriver discovers Firefox. The targeted override smoke ran the first command below with an explicit executable. Firefox 161.0.1 completed the manager workflow. [Smoke output](evidence/firefox-regressions-20261203.txt)

```sh
ENGINE=firefox WEBDRIVER_URL=http://127.0.0.1:18685 node qa/integration.cjs --webdriver --management
ENGINE=firefox WEBDRIVER_URL=http://127.0.0.1:18685 node qa/integration.cjs --webdriver
ENGINE=firefox WEBDRIVER_URL=http://127.0.0.1:18685 node qa/integration.cjs --webdriver --management --regressions
ENGINE=firefox WEBDRIVER_URL=http://127.0.0.1:18685 node qa/integration.cjs --webdriver --regressions
```
