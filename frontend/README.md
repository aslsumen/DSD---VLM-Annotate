# VLM Annotate — frontend

React + TypeScript single-page app for **VLM Annotate**, a university DSD
project. It follows the Requirements Definition v1.2 and Design Description v1.2
and the "Industry" visual system of the Claude
mockup: Barlow Condensed headings over Barlow, a steel-blue accent and square
hairline frames with registration corners, in light and dark themes.

The loop is **dataset → prompt → detection → review**, with
sign-in, global roles and invitations.

No component library, no Tailwind, no router library: plain CSS in
`src/styles.css` and a hand-written hash router.

## Requirements

- Node.js 20.19+ or 22.12+ (Vite 7) — developed with Node 24
- npm 10+
- The FastAPI backend from `../backend` on `http://127.0.0.1:8000` for real data

## Install

```bash
cd frontend
npm install
```

`package-lock.json` is committed, so `npm ci` also works for a clean,
reproducible install.

## Development

Start the API and a worker first (from the repository root):

```bash
cd backend
../.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000   # terminal 1
../.venv/Scripts/python.exe -m app.worker --loop                  # terminal 2
```

Then, in another terminal:

```bash
cd frontend
npm run dev
```

Open <http://localhost:5173>. The interface uses relative `/api/v1/...` URLs.

### How the proxy works

`vite.config.ts` maps every request starting with `/api` to the backend
(`server.proxy` and `preview.proxy`), which covers the JSON API and `/api/docs`
and avoids CORS during development. In production FastAPI serves the built
`dist/` folder at `/`, so the same relative URLs work without any proxy.

The fonts are loaded from Google Fonts (`index.html`); without network access the
app falls back to the system sans-serif.

## Accounts and sign-in

At start-up the app verifies the session or anonymously checks access to `GET /api/v1/datasets`:

| Mode | When | What the user sees |
| --- | --- | --- |
| Checking access | An access check or retry is in progress | Loading status while the workspace stays closed |
| Signed in | A session token is stored and `GET /auth/me` accepts it | Sidebar with the user's name and global role; pages filtered by role |
| Development | The anonymous dataset request returns HTTP 200 with a valid dataset list | Development mode, with the demo controls and a **Sign in** link |
| Signed out | The backend returns 401 for anonymous access, or an active session ends | Sign-in and public account pages |
| Authentication unavailable | The access check is forbidden (403), fails to reach the server, or returns a server error or unexpected response | An access error with **Try again**. Dataset pages stay gated |

- **Sign in** (`POST /auth/login`) stores the session token in `localStorage`
  (`vlm-annotate.api-token`) and sends it as `Authorization: Bearer <token>`.
  Wrong credentials and a locked account always show the same message (NFR-14).
- **Session checks.** The browser checks `/auth/me` 30 seconds after the previous check settles.
  Checks time out after 10 seconds of active browser time. A verified role change updates the route
  guards. A current authenticated 401 ends the session and stops protected requests and polling.
  A 403, timeout, server or transport error from the session check closes the workspace and keeps
  the token for retry. The app retries a stored session at the next check or when **Try again** is
  selected. A resource-level 403 denies that request and leaves the session in place.
- **Review after reauthentication.** The same user can recover the review route and in-memory edits
  after expiry or a temporary outage. A verified account change or explicit logout resets a private
  route to Datasets and clears drafts across tabs. Reloading the document also clears unsaved edits.
- **Sign out** is available in the workspace sidebar. It closes the workspace locally, aborts pending
  client work and attempts revocation with the outgoing bearer token. A failed logout reports that
  server revocation could not be confirmed. A confirmed logout in the initiating tab returns to
  Development mode only after a successful anonymous check.
- **Tabs.** A tab closes its workspace when the shared token is removed. A new token opens a
  workspace after successful verification. Other tabs show sign-in after a shared sign-out,
  including in development. Refreshing without a stored token repeats the anonymous access check.
- **Invitations** (Users page): when the server sends emails (`VLM_EMAIL_BACKEND`), the
  "Invitation created" dialog confirms the email is queued for delivery. With email disabled,
  it asks the inviter to share the link. Either way the link is shown
  once. `#/invite/:token` creates the account
  (full name + password, at least 8 characters); used or expired links show an
  explicit message (NFR-11, 48 h).
- **Forgot password** (`#/forgot-password`): reads `email_delivery` from the public
  `GET /health`. With email it shows a form, then "Check your email" (same answer for
  unknown addresses). Without email it explains that an Administrator shares the link.
- **First administrator**: created with `POST /auth/bootstrap` and
  `VLM_BOOTSTRAP_TOKEN` (see the installation manual); there is no UI for it.
- **Roles**: Administrators and Dataset Administrators see Export and Users,
  create datasets, upload, manage members and launch searches. Annotators only review.
- **Dataset members** (dataset page): `GET`/`POST /datasets/{id}/members`.
  Administrators get account suggestions from `GET /auth/users`; Dataset
  Administrators type the email and can add Annotators and Dataset Administrators
  (not Administrators); they remove Annotators only. An unknown email
  offers an invitation. Accepting an invitation creates the account but grants no
  dataset: add the person afterwards. Removing a member has no API route yet.

## Native dataset and search routes

The workspace uses the implemented FastAPI routes under `/api/v1`. Administrators see all datasets.
Dataset Administrators and Annotators see their memberships. The server checks every protected operation.

| Screen | Requests and behavior |
| --- | --- |
| `#/` | Filter accessible datasets by name while `GET /datasets/stats` loads video and search counts and your review progress. |
| `#/workspace/datasets/:id` | Read the dataset, list/upload videos, delete a video, and read paginated search history. Deleting a video also removes its associated reviews. Managers confirm **Delete dataset** by name. The request sends `If-Match` with the dataset tag and the displayed video and search counts. A changed summary returns 412 and requires confirmation again. Active work returns `409 DATASET_BUSY`. Managers also see **Members**: list, add an existing account by email, or invite a new one. |
| `#/workspace/datasets/:id/searches/new` | Submit one prompt and optional title to `POST /datasets/{id}/searches`. A retry after a lost response uses the same body and idempotency key. |
| `#/workspace/datasets/:id/searches/:searchId` | Poll `GET /searches/{id}` after each previous load settles. The parent supplies the state and counts. Its linked jobs supply model, progress and errors. Managers can cancel active work and retry failed jobs. **Run on N new videos** sends `POST /datasets/{id}/searches/{search_id}/extend` for newly eligible videos (DS-7). Canceled jobs are terminal on this backend. |
| `#/workspace/datasets/:id/searches/:searchId/review` | Read candidates from the selected search and save decisions through `PUT /candidates/{id}/annotation`. |
| `#/export` | Managers see the dataset export availability notice. Project ZIP export remains available through the legacy project API. Accepted candidates are always exported; **Include rejected candidates as negatives** (`include_rejected`, off by default, EXP-2) and **Include unreviewed candidates** add the others, and the export list tags exports that hold them. |
| `#/users` | Manage invitations and list users. Administrators see every account and can change, deactivate or reset it. Dataset Administrators see Dataset Administrators and Annotators, read-only. Annotators have no Users page. |
| `#/email` | Administrators only. Shows the email settings from `GET /admin/email` (read-only, never the SMTP password), the queue and latest failures, warns about overdue and stuck deliveries, tests the sender (`POST /admin/email/test`, API log only in console mode) and asks for confirmation before clearing all given-up emails (`DELETE /admin/email/failed`). Polls every 5 s while emails are waiting. |

Legacy project links and pre-cutover dataset/search bookmarks open the dataset list. Project IDs, action IDs, dataset IDs and search IDs belong to separate namespaces. This change does not convert legacy records.

## Review screen

- One list with the candidates of every video of the search, filtered by status
  (All, Unreviewed, Accepted, Rejected) with counts, the number of videos, and a
  sort by confidence or time. There is no filter by video (NFR-7).
- Each row shows a **thumbnail** (REV-1): the frame at the middle of the model
  proposal, decoded in the browser from the protected preview clip. Only rows near
  the screen are read, two at a time. A row keeps its time placeholder when the
  clip was not generated or cannot be decoded. Corrected bounds change the time
  label, not the picture.
- The **full video** plays from the selected candidate's start; the reviewer can
  move before and after it (REV-1). **Proposal preview** plays the stored interval shown above the
  player. The bounds editor identifies the original model interval and the annotation to save.
  An invalid interval shows an immediate error and disables both verdicts and their shortcuts.
- A full-video strip shows every candidate of that video; a zoomed track with
  draggable start/end handles, steppers and numeric fields adjusts the
  bounds (REV-2). The model times stay stored (NFR-5).
- **Frame mode.** A video with an exact frame index (constant-frame-rate MP4/MOV/M4V, see
  `docs/ARCHITECTURE.md` §Frame-accurate review) shows `Frame n / total` under the player and
  everything works in frames: the Start and End fields are frame numbers (End is the last
  included frame), the steppers, handle arrows and drag move by one frame (Shift: ten, no 0.5 s
  step), the length reads `122 frames · 4.07 s`, and **Set start / Set end** copy the frame on
  screen. Frames are numbered from 0. An untouched candidate is not marked adjusted and sends no
  corrected bounds; the Proposal preview has no frame numbers, so a frame key or Set start/end
  first switches to the full video at the same moment. A **Frames | Seconds** control (frame-accurate videos only, remembered in `localStorage`) switches the editor to the old seconds fields and ±0.5 s steppers; the server still snaps the saved interval to frames, so the values shown after saving are the snapped ones, and the frame keys work only in Frames. Other videos (WebM/MKV, variable frame
  rate, a late first frame, or uploaded before the index existed until `python -m
  app.reprobe_frames` runs) keep the seconds UI with ±0.5 s steppers.
- **Accept / Reject** are equal-size buttons. Reviewers can change or clear their decisions. Unsaved edits are labeled until a verdict is saved.
- A **Mock candidates** banner is shown when the search used the `mock` model.

| Key | Action |
| --- | --- |
| `A` (or `J`) | Accept |
| `R` (or `F`) | Reject |
| `N` | Next unreviewed |
| `↓` / `↑` | Next / previous candidate |
| `Space` | Play / pause |
| `?` | Shortcuts |
| `,` / `.` | Previous / next frame (`Shift`: 10 frames; frame mode only) |
| `←` / `→` | Same, while the video itself has focus (frame mode only) |
| `[` / `]` | Set start / end (last included frame) to the frame on screen (frame mode only) |

Shortcuts are disabled while typing in a field. The frame keys are matched by physical key
position (`event.code`), so they work on layouts where `<` or `[` need Shift or AltGr; the
`Set start` / `Set end` / frame-step buttons next to the player do the same.

## Scripts

| Command | What it does |
| --- | --- |
| `npm run dev` | Vite dev server on port 5173 with the `/api` proxy |
| `npm run build` | `tsc --noEmit` (strict type check), then `vite build` → `dist/` |
| `npm run preview` | Serve the built app on port 4173 with the same `/api` proxy |
| `npm run test` | `vitest run` — formatting, routing, search/review, members, thumbnails and candidate paging |
| `npm run test:browser` | Build, then the end-to-end suites against a real API with the mock model |

## Project layout

```
frontend/src/
  main.tsx                React root
  App.tsx                 session provider, route table, role guards
  types.ts                TypeScript mirror of backend/app/schemas.py
  styles.css              design tokens, components, light/dark, responsive
  lib/
    api.ts                typed fetch/XHR client, ApiError, session token
    session.tsx           sign-in state (signed in / development / signed out)
    search.ts             job progress and review helpers
    members.ts            invitation and membership rules
    thumbnails.ts         preview-clip frame extraction, queue and cache
    router.ts             hash routes
    format.ts, hooks.ts   formatting, data loading and stored preferences
  components/
    ui.tsx                icons, frames, chips, notices, dialog, toast
    Shell.tsx             sidebar layout, theme toggle, sign out
    MembersPanel.tsx      dataset members on the dataset page
    InviteDialog.tsx      invitation form, shared with the Users page
    CandidateThumbnail.tsx  lazy picture of a review list row
  pages/
    AuthPages.tsx  DatasetsPage.tsx  DatasetPage.tsx  NewSearchPage.tsx
    SearchPage.tsx  ReviewPage.tsx  ExportPage.tsx  UsersPage.tsx
```

## Contract limits

- Dataset-scoped export exists (`POST/GET /api/v1/datasets/{id}/exports`) and the export screen uses it.
- The candidate endpoint pages with `limit` (1…1000, default 200) and `offset`. The client reads pages of 1,000 until one is incomplete, so every candidate is listed. A row seen twice means a candidate was inserted before the offset during the read: the client still reads to the last page, then reads the list again, three times at most, and reports `CANDIDATES_CHANGED` with the rows of every read. The result also carries `changed`: true when the list shifted during every read, or when a 5xx or network failure ended the loading after a shift was seen (the failure is then the error reported). A complete read that sees no shift clears it, since that read stands alone. Both screens then show only the number of candidates loaded ("N candidates loaded" in the search title and Done step), never the search's `candidates_total`. If a new read fails on the server or network side, the rows read before it stay listed with **Retry**. A deletion during the read is not detected (the listing has no total). If a later page fails on the server or network side, the rows already read stay available with **Retry**. Dataset cards and history use the candidate and reviewed totals returned by the search list. History also uses its blended progress value.
- Signed-in playback sets `<video src>` to the same-origin `/stream` or `/clip` URL after `POST /auth/media-session` stores the `vlm_media` HttpOnly cookie, so the browser streams with Range requests and seeks. If the element errors, one Bearer `Range: bytes=0-0` probe distinguishes a server error (shown), an expired cookie (re-minted once, position kept) and an unplayable format.
- The backend accepts edits to saved annotations and does not lock a video to a reviewer across searches. The UI locks saved decisions and recognizes another reviewer in the loaded candidates. Concurrent decisions require server enforcement.
- Thumbnails come from `GET /api/v1/candidates/{id}/thumbnail` (one JPEG, extracted per request by the server), at most four at a time and only for rows near the screen.
- Members can be added and removed; pending invitations cannot be listed. Session refresh and password reset are pending on this base.

### Authenticated review regression tests

From the repository root, with Python 3.12+, Node 22.12+ and npm:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e './backend[dev]'
cd frontend
npm ci
npx playwright install chromium webkit
npm run test:browser
ENGINE=webkit npm run test:browser
```

`node qa/integration.cjs --dataset-ui` runs only the members, invitation,
thumbnail and large-queue checks (after `npm run build`). Set `QA_TRACE` to a
folder to keep a Playwright trace of each failing check
(`npx playwright show-trace <file>`), for instance to look into an intermittent
WebKit failure.

On Windows use `.venv/Scripts/python.exe` for the installation step. The runner
also accepts an absolute `VLM_PYTHON` path. Set `CHROME_CHANNEL=chrome` to run
against installed Chrome. The suite builds the frontend, migrates temporary
SQLite storage, starts FastAPI on loopback, uploads generated video and drains
the mock worker. It checks the native saved interval in SQLite and independently exercises the supported legacy project ZIP, its manifest and both OpenLABEL schemas. The end-of-video fixture places mock
candidates at the measured duration before exercising unedited Accept and Reject.
The pending upload test stalls the browser request before forwarding any bytes.

The production probe rounds duration to milliseconds before upload persistence.
An interval may end exactly at that duration. For imported sub-millisecond
metadata the editor's last selectable position is the last whole millisecond
inside the supplied video length. Typed values beyond the supplied duration
are rejected.

The session monitor treats 401 as definitive expiry. A 403 denies access, while
503 and timeout leave verification temporarily unavailable. In each case the
protected workspace closes and pending client requests are canceled. Temporary
failures retain the bearer for revalidation; same-user review drafts can be
restored. A canceled upload may need to be selected again. A PUT already accepted
by the server can survive the browser cancellation. Future resumable uploads or
post-recovery reconciliation should preserve the access gate.

NFR-1/2 name desktop browsers and mobile Safari without version numbers.
For the current session client the API floor is Chromium/Edge 124, Firefox 124
and Safari/iOS Safari 17.4. Chromium 116 supports AbortSignal.any, but through
123 its timeout signal can report AbortError instead of the TimeoutError used
by the client. These are API floors, not acceptance-test results for those
versions. Supporting earlier versions would require a shared signal composition
implementation with listener cleanup on successful requests, timeout cleanup,
abort-reason propagation, and session-change tests across JSON requests and
sign-in. See [MDN browser compatibility data](https://github.com/mdn/browser-compat-data/blob/main/api/AbortSignal.json).
