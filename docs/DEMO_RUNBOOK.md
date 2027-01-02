# Demo Runbook

Use this for a Sprint demo / final RC walkthrough. The commands below use the Windows setup in
[INSTALLATION_MANUAL.md](INSTALLATION_MANUAL.md), which also covers macOS and Linux.

> The default build uses the **mock adapter**. Say so at the start. The demo proves the pipeline, the review
> contract and the export — not model accuracy. The real `videojev` adapter (VideoJev-4B) is available on a
> correctly configured WSL2 GPU worker (see "Real model path" below; the Windows root `.venv` honestly reports it
> unavailable). Real evidence covers a 40 s smoke, three matched clips and `long_10min`; full 20/30-minute and
> product-footage accuracy were not validated — do not claim them. The 2026-12-04 53-video result is historical only.

**Security default (2026-12-19):** sign-in is enforced by default (`VLM_AUTH_REQUIRED=true`, launchers and
`.env.example`). Use explicit auth-required accounts for every demo; do not downgrade to open mode in front of an
audience. `-OpenLocal` / `--open-local` (or `VLM_AUTH_REQUIRED=false`) is only for an isolated local UI rehearsal
and must never be exposed. API docs are off under auth-required unless `VLM_EXPOSE_API_DOCS=true`.
The UI works on datasets and searches; legacy projects are not shown. The Export page builds one ZIP per
dataset (all its searches; Administrators and Dataset Administrators only), and members are added in the
**Members** section of the dataset page, where **Remove** revokes access (the annotations stay). Signed-in playback streams through the media-only `vlm_media` cookie set after sign-in (HTTP is fine on a LAN; the cookie is just not `Secure` there); the legacy `VLM_API_TOKEN` mode still cannot play media (R-18). See [integration results](TEST_PLAN.md#2026-11-28--pr-56-integrated-with-51).

### Users and access: demo highlights

- Three roles: Administrator, Dataset Administrator and Annotator. Dataset access for non-Administrators also requires membership.
- Invitations are single-use, expire after 48 hours by default and can be shared manually when email is unavailable.
- Administrators can create single-use password reset links, valid for 30 minutes. Setting a new password revokes the account's existing sessions.
- Administrators can deactivate accounts, signing them out while preserving memberships and review decisions.
- Sessions have a two-hour inactivity timeout by default. Session checks do not extend it; other background data polling can still count as activity, so do not claim a strict user-interaction timeout on polling screens.

## 1. Pre-flight (10 minutes before)

Build the UI from `frontend/` with `npm run build`. Use an isolated local demo database and storage
directory and migrate it with Alembic. Start both the API and worker with the same database and storage settings,
**`VLM_AUTH_REQUIRED=true`**, `VLM_AUTO_CREATE_SCHEMA=false`, `VLM_API_TOKEN` empty, and `VLM_VLM_ADAPTER=mock`.
The simplest path is `scripts/vlm.ps1 start -Detach` / `scripts/vlm.sh start --detach` (they apply these defaults
and print the active auth mode). Create the demo accounts first with `scripts/vlm.ps1 admin` / `vlm.sh admin` and
invite the reviewer accounts you will demonstrate.

```powershell
# terminal 1 — API
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000

# terminal 2 — worker
cd backend
..\.venv\Scripts\python.exe -m app.worker --loop

# terminal 3 — checks
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Invoke-RestMethod http://127.0.0.1:8000/api/v1/system/media
```

Checklist:

- [ ] Browser at <http://127.0.0.1:8000> shows Datasets and the sidebar says **Development mode**
- [ ] Demo storage is writable and disk free > 2 GB
- [ ] A short local MP4 is available (a 30-second synthetic 720p clip works)
- [ ] Worker shows "worker started" in its log

## 2. Plan A — live path (6–8 minutes)

1. Select **New dataset**, enter a name, and create it.
2. Upload the short MP4 and check the resulting duration and ready state.
3. Open **New search**, describe the event in free text, select the `mock` model, and choose **Run search**.
4. Watch the search status update. To reliably show **Queued**, start the worker after the search is
   saved. With a short clip, the worker may finish between polls. Reload the search URL and confirm it still opens.
5. Choose **Review candidates**. Select a candidate, check that the full video seeks to its start, and play it.
6. Accept one candidate with a corrected timestamp and reject another if available. Select the **Accepted**
   filter, reload, and check that the saved decision remains. Return to the dataset and reopen the search.
7. For the export segment, use **Export → Download JSON** to show accepted annotations. The separate ZIP
   package can also demonstrate `manifest.json`, `labels.csv`, extracted clips, and `provenance.mock = true`.

### Real model path (optional, GPU worker)

Start the worker as in [INSTALLATION_MANUAL.md](INSTALLATION_MANUAL.md) §5.1 (`VLM_VLM_ADAPTER=videojev`,
`VLM_VIDEOJEV_CONFIG=video_grounding/configs/rtx3070.yaml` on an 8 GB laptop), then repeat Plan A with a
short clip using the `videojev` model.
On 2026-11-23, the team ran the web flow with VideoJev-4B on an RTX 3070 Laptop GPU and a 52-second public clip.
The worker produced a candidate in about 51 seconds. Source and preview playback, review and export worked,
and the ZIP recorded `provenance.mock = false`. [GPU smoke evidence](https://github.com/aslsumen/DSD---VLM-Annotate/pull/53)

Rehearse with the selected clip and record the model and per-video feature cache state with the measured time.
[Single-prompt speed results](../video_grounding/docs/EVALUATION.md#speed-kpis)

## 3. Plan B — prepared fallback

If the live flow fails (worker crash, ffmpeg issue, browser problem):

- Show the [Sprint 3 P0 verification](IMPLEMENTATION_LOG.md#2026-11-20--sprint-3-alpha-search-resilience)
  and the API/worker smoke evidence in `docs/evidence/`.
- Play the pre-exported `dataset.zip` from the last successful run (keep one locally, never commit footage).
- Show the API docs page and the test output recorded for the current build.

Do **not** improvise a claim that the demo worked. State what failed and what the evidence shows.

## 4. Recovery steps

| Symptom | Action |
|---|---|
| Job stuck queued | Start/restart the worker; check its terminal for errors |
| Search saved, but queueing could not be confirmed | Use **Retry starting search** on the same form. It reuses the saved search and enqueue key. **Open the saved search** shows what the API has stored. |
| Saved search has no jobs after navigating away | Open the dataset and check **Run searches on new videos** after checking the saved search status. This is the existing missing-video flow and is separate from the same-form retry. |
| Upload 422 | Try the known-good demo file; check `/api/v1/system/media` |
| Export not ready | Wait for the worker; check job status and `error_message` |
| Page blank | Rebuild frontend (`npm run build`) and refresh; check uvicorn is serving `/` |
| 401 | In a signed-in session, sign in again. For the local Alpha demo, verify the API started with auth OFF and the static token empty. |

## 5. Presenter allocation

Fill with real names only when the team supplies them:

| Segment | Presenter | Backup |
|---|---|---|
| Problem and scope | TBD | TBD |
| Requirements and design | TBD | TBD |
| Live demo | TBD | TBD |
| Evidence and plan | TBD | TBD |

## 6. Questions to expect

- *"Is that a real model?"* → Not in the mock demo (labelled). A real model, VideoJev-4B, is integrated as the `videojev` adapter and has only reference numbers on Charades-STA (it may have seen that set in training, which is unverified, so they do not show accuracy on new footage); on held-out long YouCook2 and ROAD videos (2026-12-04) it covers 90% of the true cooking events and 89.5% of the driving events against the 85% target (driving chance level 67%, only turns clearly above chance; one-to-one IoU 0.3 recall is 86% and 47.5%), and on driving it barely tells present from absent actions (8.3 vs 9.4 candidates per prompt), so review every candidate; validation on product footage is pending.
- *"Why 8 GB?"* → The dev laptop's GPU; VideoJev-4B runs on it with CPU offload. Report measured time for one video × one prompt, with model/cache state, from [the speed results](../video_grounding/docs/EVALUATION.md#speed-kpis); 7B bf16 does not fit.
- *"What if the model is wrong?"* → A human labels every candidate; the proposal is preserved separately.
- *"Can two reviewers work at once?"* → Yes at the API level; the queue is single-worker today.
