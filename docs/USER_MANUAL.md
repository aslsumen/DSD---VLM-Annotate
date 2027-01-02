# User Manual

## Dataset and search workspace (Sprint 4)

1. Sign in. Administrators can open all datasets. Other users see assigned datasets. Type in **Search datasets by name** to filter the list: case and accents are ignored, and every word must appear in the name.
2. As an Administrator or Dataset Administrator, choose **New dataset**, enter its name, then use **Choose files** to upload videos (`.mp4`, `.mov`, `.m4v`, `.webm` or `.mkv`). The tested profile covers videos up to five minutes at 720p or 1080p. Open **New search** when at least one video is ready. To delete a dataset, open it and choose **Delete dataset**, then type its name to confirm. Its videos, searches, candidates, preview clips, every review decision and every export are permanently deleted, and members lose access. The button is disabled while a search runs: cancel the search or wait for it to finish first. Active video jobs and exports also block deletion. If the video or search count changes, review the new totals and enter the name again. If someone deletes and recreates the dataset while the confirmation is open, reopen the dataset and verify its contents before confirming again. The worker may finish removing files after the dataset disappears from the list.
3. Enter a prompt and choose **Improve prompt** to have Gemini rewrite it with the built-in visual, atomic VLM rewrite instruction; optionally open **Custom rewrite instruction (optional)** for extra guidance, then apply or discard the suggestion. The model selector shows the test adapter as *Mock (test)*: it returns random intervals for trying out the workflow and does not analyze the video. Choose the model and **Run search**. A single search covers every ready video. Open a search from the dataset history to check its progress. Each video row has a **Stages** button that expands its stages (queued, preparing, scanning, refining, finalizing, clips) with durations; scanning and clips also show windows or clips done and an estimated time left (shown after three windows or clips), and scanning splits its time into clip cutting and model time (the model time includes video decoding). Refining shows its pass number without an estimate, a stage with nothing to do shows "skipped", and windows the model could not score show as "failed". A finished video keeps the time each stage took. Managers can cancel active work and retry failed or canceled videos/jobs (and restart a canceled search); finished videos and their candidates are kept. Candidates from completed videos are reviewable while the rest of a batch is still processing, and the review list refreshes automatically.
4. Choose **Review candidates**. Select a row to seek the full source to the annotation start. **Proposal preview** plays the stored preview interval, which includes about one second of context before and after the proposal; **Play selected interval** plays the full source bounded to the selected bounds and stops/rewinds at the end, while **Play full context** lets the whole source run. The timeline legend identifies candidate states, the model and annotation bounds and the playback position. Edit the bounds and optionally enter a note. For videos with a frame index the editor works in frames: the page shows `Frame n / total` under the player, **Previous Frame** / **Next Frame** (or **,** and **.**, Shift: ten) step one frame, and **Set Start = Current Frame** / **Set End = Current Frame** (or **[** / **]**) copy the frame on screen into Start and End. The End field is the last frame that is still part of the clip (counting from frame 0). What you see as frame *n* is exactly frame *n* of the exported clip. A **Frames | Seconds** switch above the Start and End fields (frame-accurate videos only, remembered in your browser) turns the editor into the plain seconds fields with 0.5 s steppers; either way a saved interval is snapped to whole frames, so the seconds you see after saving are the snapped ones. Other videos keep the seconds fields. Bounds saved earlier are not changed until you save them again; saving snaps them to whole frames. Both verdicts and their keyboard shortcuts become available when the interval is valid and the candidate is editable. Signed-in playback streams: the video starts after its first bytes and seeking does not wait for the whole file. Each row shows a picture taken from the middle of the model's proposal; a row without a picture shows its start time only. Every candidate of the search is listed, however many there are. If some of them cannot be loaded, or the search keeps adding candidates while the list loads, a banner says so: review the ones shown or choose **Retry**.
5. Decisions are **reversible and independent per reviewer**. Every signed-in user (including Administrators and Dataset Administrators) has their own annotation per candidate; you see only your own decision, and another reviewer's verdict never appears in your list or review view. Clearing or changing your decision never changes anyone else's. The export takes the latest saved decision per candidate and records how many reviewers annotated it. The reviewer name is never exported.

   - Open an accepted or rejected candidate to change the verdict. **Clear decision** returns it to unreviewed.
   - While **Loading saved decision…** is visible, you can start a note on an unreviewed candidate. Wait for Accept or Reject to become available before using the buttons or the A/R shortcuts.
   - **Your draft is preserved** means that the write was rejected or the saved decision changed during editing. Compare your local fields with the current saved decision. **Use my draft with this version** lets an authorized reviewer continue editing. Choose Accept, Reject or Clear separately to submit. **Discard local draft** drops the local edits and shows the saved state.

   A later dataset export includes the current decisions. Administrators and dataset administrators can download dataset exports. Managers can delete individual videos and their reviews.

### Run an existing search on new videos

Open the search and choose **Run on N new videos**. Return to the tab to refresh the count after an upload.
The search keeps its prompt, model and review queue. It skips videos already included. Searches with an explicit
selection and older searches without a recorded scope only accept later uploads. If the original settings are unavailable, start a new search. Elapsed time covers the currently linked jobs and includes idle time between runs; earlier attempts replaced by a manual retry are excluded.

### Give people access to a dataset

Administrators and Dataset Administrators open the dataset and use the **Members** section.

- **Existing account:** type the email and choose **Add member**. Administrators get suggestions. Dataset Administrators can add Annotators and Dataset Administrators, not Administrators.
- **New person:** choose **Invite new user** (Dataset Administrators can invite Annotators and Dataset Administrators; only an Administrator invites another Administrator). The dialog shows the single-use link and its expiration date. Copy it before closing the dialog. If email delivery is enabled, the server queues an invitation. Otherwise, share the link with the person yourself.
- After an invited Dataset Administrator or Annotator creates their account, **add their email** in **Members** to grant access to this dataset.
- An invited Administrator can open every dataset as soon as they create their account.

- **Remove a member:** choose **Remove** on their row and confirm. They can no longer open the dataset; the review decisions they saved are kept. Administrators can remove anyone. Dataset Administrators can remove Annotators only, and not themselves. Removing an Administrator only takes them off the list: Administrators open every dataset.

Reactivate a deactivated account before assigning it to another dataset. Existing memberships are preserved.

**Manage accounts (Administrators):** in **Users**, **Change role** sets the global role of an account (the server applies it on the person's next action; a workspace they already have open shows the new role, menus and pages within about 30 seconds, when it next checks the session; dataset memberships are kept). **Deactivate** signs the person out everywhere and blocks sign-in ("This account has been deactivated. Contact your administrator."); their memberships and review decisions are kept, and **Reactivate** lets them sign in again with their current password. A deactivated account that has had too many failed sign-in attempts sees the temporary lockout message ("too many failed sign-in attempts") until the lockout ends; reactivating it clears the lockout. You cannot change your own account: another Administrator has to, and at least one active Administrator always remains. Dataset Administrators also see **Users**, limited to Dataset Administrators and Annotators and without these buttons; Annotators have no Users page.

**Account recovery** — When email delivery is enabled, choose **Forgot password?** on the sign-in page to request a reset link. An Administrator can also generate a link in **Users → Reset password** and share it with you. The link works once and expires 30 minutes after creation. Choose a password of at least 8 characters. Changing it signs out every active session of the account.

After **2 hours of inactivity** a session is revoked on its next request with a readable sign-out notice. Any authenticated request resets the inactivity timer.

Account recovery, keyboard shortcuts and the current route table are in the [frontend guide](../frontend/README.md).

## Archived Sprint 2 walkthrough

The sections below describe the earlier project-based interface and export format. Use the instructions above for the native workspace.

> **Current limitation — read before demoing.** By default, candidate intervals are produced by the **mock
> adapter**: a deterministic generator that does *not* look at the video pixels. The UI shows a MOCK banner on
> such jobs and the exported manifest marks them. A real detector, the `videojev` adapter (VideoJev-4B), is
> available on a worker configured with a GPU ([INSTALLATION_MANUAL.md](INSTALLATION_MANUAL.md) §5.1). It is
> integrated, but not yet validated on product footage. Search time is measured for one video and one prompt
> per job; see the [single-prompt speed results](../video_grounding/docs/EVALUATION.md#speed-kpis) for actual
> times and model/cache conditions. Later searches reuse visual features for the same uploaded video.
> Deleting the video or its project clears those features. Deleting a search keeps them available for other searches.
> With it, review every candidate: on held-out long videos it found 86% of the true cooking events and 47% of the true driving events, and on driving it gives almost as many candidates for actions that are not in the video as for ones that are (`video_grounding/docs/EVALUATION.md`).

## 1. What you can do

1. Organise work into **projects** (datasets, from the v1.2 vocabulary — see the note above).
2. Describe the action you are looking for in **natural language**.
3. Upload a long single-view RGB **video**.
4. Start **asynchronous** processing and watch its progress.
5. **Review** timestamped candidates and label them true/false positive.
6. **Export** a dataset ZIP with labels, clips and provenance.

## 2. Sign in / access

If the deployment sets `VLM_API_TOKEN`, the UI asks for an API token once and remembers it in the browser's
local storage. Without a token, the API returns `401 UNAUTHENTICATED`.

## 3. Create a project

1. Open the app (`http://127.0.0.1:8000` or the Vite dev URL).
2. On **Projects**, choose a name (e.g. *Street interviews*) and an optional description.
3. Select **Create project**. The card shows counts of videos, candidates, reviewed items and exports.

Deleting a project removes its videos, clips, jobs, labels and exports. The confirmation dialog is deliberate:
there is no undo.

## 4. Define the action

Inside a project, in **Action definitions**:

- **Name**: a short handle (`person waves`).
- **Description**: the sentence the model will receive. Be concrete about appearance, motion and viewpoint:
  *"a person raises their right hand and waves at the camera, upper body visible"*.
  Vague text produces vague candidates. At least 3 characters are required.
- Names must be unique within a project; the API returns `409 ACTION_NAME_ATTACHED`… (see
  [API_CONTRACTS.md](API_CONTRACTS.md)) if duplicated.

## 5. Upload a video

1. Choose an action-agnostic video file: `.mp4 .mov .m4v .webm .mkv`.
2. Limits: up to **2 GiB** and **4 hours**; the product target is **10–30 minutes**.
3. Upload streams to the server with a progress bar. The server verifies the container signature, probes the
   duration and only then marks the video **ready**.
4. Rejections are explicit: `UNSUPPORTED_VIDEO_EXTENSION`, `UNRECOGNISED_CONTAINER`, `UPLOAD_TOO_LARGE`,
   `VIDEO_DURATION_OUT_OF_RANGE`, `MEDIA_PROBE_FAILED`.

The original filename is kept as metadata; the stored file gets a generated name.

## 6. Start processing

1. In **Processing**, choose a ready video and an action.
2. Select **Start processing**. The request returns immediately; the job appears as **queued**.
3. A separate worker process picks it up: **running** with a progress bar, then **succeeded** or **failed**
   with an error code.
4. **Retry** is available for failed jobs. **Cancel** is available while a job is queued.
5. The list refreshes automatically every two seconds while something is queued or running.

If no worker is running, jobs stay queued — this is the most common setup mistake.

## 7. Review candidates

Open **Review** for a succeeded job.

| Control | Effect |
|---|---|
| Candidate row | Seeks the source video to the preview start and loads the clip |
| **True positive (J)** | Saves `true_positive` for this candidate |
| **False positive (F)** | Saves `false_positive` |
| **Reset to unreviewed** | Deletes the label; the candidate returns to the unreviewed pool |
| **Play clip** | Plays the generated preview clip; disabled with an explanation if extraction failed |
| ← / → | Previous / next candidate |
| Space | Play/pause the active player |
| Filters | All · Unreviewed · True positives · False positives |
| Correction fields | Optional new start/end in seconds; validated (`0 ≤ start < end ≤ duration`) |
| Auto-advance | Moves to the next unreviewed candidate after a label |
| Reviewer / note | Stored with the label; reviewer is remembered in the browser |

The counter shows how many candidates remain unreviewed. **An unreviewed candidate is not a negative**; it is
simply not part of a verified dataset yet.

If the job used the mock adapter, a banner states that no pixels were analysed. Jobs from the `videojev` adapter have no such banner; their candidates may be zero for a video (the action does not occur) or many (all events are kept, best score first).

## 8. Export a dataset

1. In **Exports**, choose whether to include unreviewed candidates (default **no**).
2. The export runs asynchronously; when it is **ready**, select **Download**.
3. The ZIP contains `manifest.json`, `labels.csv`, `README.txt` and `clips/`.
   Format details: [DATASET_FORMAT.md](DATASET_FORMAT.md).

The server refuses to export when nothing has been reviewed (`NO_REVIEWED_CANDIDATES`) unless you explicitly
include unreviewed items.

## 9. Keyboard and accessibility

- All controls are focusable and labelled; status changes are announced through an `aria-live` region.
- Shortcuts are disabled while typing in an input or textarea.
- Frame-accurate videos add `,` / `.` (previous / next frame, Shift for ten) and `[` / `]` (set start / end to the current frame); they use the physical key position, so they work on every keyboard layout, and only while the bounds are shown in **Frames** (see the **Frames | Seconds** switch above the Start and End fields).
- The layout works at 375 px (single column) and 1440 px (two columns).

## 10. Known limitations (Sprint 2)

| Limitation | Effect | Planned |
|---|---|---|
| Mock candidate generation (default adapter) | Intervals are plausible but arbitrary | Use the `videojev` adapter on a GPU worker; the real-model web smoke passed on a public clip. Product footage still needs validation |
| Real detector quality | Held-out long videos (2026-12-04): coverage 0.903 cooking and 0.895 driving vs the 0.85 target, but the driving chance level is 0.67; on driving, turns are found but lane changes sit at chance level and stops are hard to judge because candidates fill most of the timeline; a prompt for something not in the video still returns about 3.6 candidates per cooking video and 8.3 per driving video | Human review of every candidate; validation on product footage |
| Single worker | One long job delays others | Parallel workers with PostgreSQL (later) |
| No multi-user accounts **in the UI** | One shared optional token | Accounts, global roles, invitations and sessions exist in the API (2026-11-19/25); the sign-in screens are Sprint 3 work |
| No bulk review | One label at a time | Deferred (OPT-05) |
| Cancel semantics | A running ffmpeg/model call finishes; its result is then dropped | The search settles `failed` with reason "Job canceled" even if the worker is mid-run (2026-11-25), and a whole search can be canceled with `POST /datasets/{id}/searches/{id}/cancel` |
| English UI | — | Acceptable for the course |

## 11. Getting help

- API reference: `http://127.0.0.1:8000/api/docs`
- Setup problems: [INSTALLATION_MANUAL.md](INSTALLATION_MANUAL.md) §8
- Data questions: [DATASET_FORMAT.md](DATASET_FORMAT.md)

### Export formats and negative examples

Dataset exports stay an OpenLABEL 1.0.0 bundle in one ZIP (`manifest.json`, `labels.csv`, `openlabel.json`, clips). In the Export form choose **Export format** to add `activitynet.json` (ActivityNet-style localization JSON) or `thumos.csv` (THUMOS-style flat CSV) to the same ZIP. An export always holds the accepted candidates, with `label_polarity: "positive"`. Tick **Include rejected candidates as negatives** to add the rejected ones as `"negative"`, with their clips, for use as negative examples; they are left out otherwise. Tick **Include unreviewed candidates** to add the unreviewed ones as `"unreviewed"`. The export list marks each export "with rejected as negatives" or "with unreviewed" when it holds them. Reviewer identity is never exported.

If no candidates match your choices, the form explains how to adjust them. The worker checks the latest reviews when it starts building the ZIP. If no candidates still match, the export list shows **Failed** with a reason. Check the latest reviews and create a new export with the options you need.
