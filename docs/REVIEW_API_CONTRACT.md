# Review decision contract (Beta)

**Status:** D1–D5 and REV-5 formally confirmed by Judith (Product Owner) on 10 Dec 2026; phases 1 and 2 implemented
**Date:** 2026-12-10 · **Owner:** Lluís (review integrity, #68)
**Refs:** #68 · REV-3 / REV-5 · reversible review (5 Dec 2026) · `docs/QA_FRONTEND_DATASET_SEARCH_BETA.md`
**Verified against:** `main` @ `2f5cee5`

## 0. Why this document exists

The Beta objective is *"safe authorized review editing"*. Editing already works: a decision can be
changed or cleared. What is still missing is the part around it — **who** may write, **whose name is
recorded**, **what happens when two people write at once**, and **what the export takes** from a
decision that changed after it was first saved.

This document fixes those four things in one place so the backend and the review UI can be built
against the same rules. It describes the implementation and the agreed requirements. **[Dn]** refers to a confirmed decision in §9.

---

## 1. Current behaviour (verified on `2f5cee5`)

| Operation | Endpoint | What the server does today |
|---|---|---|
| Read one candidate | `GET /api/v1/candidates/{id}` | Membership check on the owning dataset (`enforce_candidate_access`, `app/access.py`) |
| List candidates of a search | `GET /api/v1/searches/{id}/candidates` | Search scoping; filters `review_state=reviewed\|unreviewed` and `verdict`; `limit` ≤ 1000, no `offset` |
| Create/update a decision | `PUT /api/v1/candidates/{id}/annotation` | **Membership only** (`app/api/candidates.py:93`). Any member may overwrite any decision in the dataset. The row stores the `reviewer` string **sent by the client**, `"anonymous"` by default (`candidates.py:119`) |
| Clear a decision | `DELETE /api/v1/candidates/{id}/annotation` | Same check; deletes the row (`candidates.py:133-135`) |
| Review state | `CandidateOut.review_state` | Derived: the row exists → `reviewed`, otherwise `unreviewed` (`models.py:334`) |

Consequences, all confirmed:

- **No ownership.** Two annotators in the same dataset can overwrite each other's decisions.
- **No attribution.** The stored reviewer is whatever the browser sent; an API client can claim any name.
- **No concurrency control.** Two authenticated writers both receive `200` and the later write wins.
  QA records this as a FAIL in `QA_FRONTEND_DATASET_SEARCH_BETA.md` (REV-3/5 row) and the Beta browser
  run reproduced it.
- **Legacy is different.** `enforce_candidate_access` returns early when the candidate has no dataset,
  so project-owned (pre-cutover) candidates remain open. That is intentional and unchanged until the
  legacy path is retired.

The export is already "latest saved decision": `_run_export_job` reads the current annotation row, uses
the corrected interval as `final` when present, and currently carries `reviewer` and `reviewed_at`
(`app/services/pipeline.py:709-773`). The confirmed export contract below excludes the annotator's
name. A candidate with no row is `unreviewed` and is skipped unless `include_unreviewed=true`.

---

## 2. Identity and roles

There are three roles (`UserRole`): `administrator`, `dataset_admin`, `annotator`. Access to a dataset
is a membership row; `administrator` is global.

The `reviewer` text column is not an identity. Proposal:

- Add **`annotations.reviewer_user_id`** — nullable FK to `users.id` with `ON DELETE SET NULL`,
  indexed. **This column decides ownership.** Nullable because existing rows and legacy rows have no
  owner; `SET NULL` because a deleted account must not take reviewed work with it, and a reused id
  must never inherit somebody else's decisions.
- Keep `annotations.reviewer` as the **display name**, written by the server from the authenticated
  user. It is widened to 200 characters, the same limit as `users.full_name`, so the full name is
  stored. It is no longer read from the request.

`AnnotationOut` already returns `reviewer`, `created_at` and `updated_at`; the proposal adds
`reviewer_user_id` (nullable) so the UI can tell "mine" from "someone else's" without guessing.

---

## 3. Write operations

### 3.1 `PUT /api/v1/candidates/{id}/annotation`

Body (unchanged except `reviewer`):

```json
{
  "verdict": "true_positive",
  "corrected_start_seconds": 12.4,
  "corrected_end_seconds": 18.0,
  "note": "starts when the worker enters",
  "reviewer": "ignored, deprecated"
}
```

Server behaviour:

1. Authorise per §4. `401` if unauthenticated on a dataset-owned candidate, `404` if not a member.
2. Validate the corrected interval against the video duration — unchanged (`422 INVALID_CORRECTED_INTERVAL`).
3. Create the row if there is none, otherwise update it. In both cases `reviewer_user_id` and
   `reviewer` come from the session principal; **`payload.reviewer` is ignored** (kept in the schema so
   the current UI keeps working; see §8).
4. If the caller is in development mode with authentication off, the synthetic principal has no user:
   the row keeps `reviewer = payload.reviewer or "anonymous"` and ownership is not enforced. This is
   the existing demo mode and is unchanged.

### 3.2 `DELETE /api/v1/candidates/{id}/annotation`

Clears the decision. The candidate returns to `unreviewed` and the row disappears (so its identity is
gone too — the export shows the candidate as unreviewed, never as a rejection). Idempotent: clearing an
already-cleared candidate returns `204`.

---

## 4. Authorization matrix

`A` = `administrator`, `D` = `dataset_admin` with membership, `N` = `annotator` with membership.
A signed-in user without membership always gets `404` (existence is not revealed).

| Existing decision | A | D | N |
|---|---|---|---|
| none (first review) | allow | allow | allow |
| own decision (`reviewer_user_id` = caller) | allow | allow | **allow** |
| someone else's decision | allow | allow **[D2]** | **403 `REVIEW_FORBIDDEN`** |
| unowned / legacy row (`reviewer_user_id` is NULL) | allow | allow **[D4]** | **403 `REVIEW_FORBIDDEN`** |

Rationale for the annotator column: an annotator is the only person who can do the work, and the
product is now reversible, so blocking them from correcting their own decision would be worse than the
risk. The Product Owner confirmed the override rules in **[D2]** and **[D4]**.

---

## 5. Concurrency

### 5.1 Precondition on updates

A client that already holds a decision sends it back with the write:

```
PUT /api/v1/candidates/42/annotation
If-Match: "7"
```

The value is the `ETag` returned by the previous save or read: `candidates.review_version`, a counter
bumped by every save and every clear. A counter is used instead of a timestamp because a clock can
repeat or move backwards, and because a decision that is cleared and re-created must not hand the new
version the old one's token.

The server claims the next version with a conditional bump and writes the decision in the same
transaction:

```sql
UPDATE candidates SET review_version = review_version + 1
WHERE id = :id AND review_version = :expected
```

If the version moved in between, the bump matches nothing and the request answers `412` (below).

- **`412 REVIEW_STALE_WRITE`**, with `details.current` holding the annotation that won.
- The losing write changes nothing. The first decision and its interval remain intact.

A conditional save whose decision **no longer exists** (it was cleared, or never saved) also answers
`412` with `details.current: null`: the caller is updating a version that is gone, and re-creating it
would resurrect a decision nobody asked to restore.

`GET /api/v1/candidates/{id}` returns the same `ETag` when the candidate is reviewed, so a client that
reopens a decision after a reload has the token to send back without converting the timestamp itself.

A successful save returns the quoted `review_version`, for example `ETag: "7"`. The UI sends this
value verbatim in `If-Match` on its next edit or clear.

### 5.2 Two first reviews at the same time

After observing an unreviewed candidate, a client can send `If-None-Match: *` on
annotation PUT. It creates a decision only while the annotation is absent, including
after a clear. Success returns `200` with the new ETag. If an authorized editor's
request arrives after another save or loses a concurrent insert, it returns
`412 REVIEW_STALE_WRITE` with the winning annotation in `details.current`.
If the version moved and the decision has since been cleared, `details.current` is null.
The loser changes neither the decision nor its version. Dataset access and the
ownership rules in §4 take precedence.

On a create-only first save, keep the draft and reload the candidate to show the
winning decision (or its cleared state) on either `412 REVIEW_STALE_WRITE` or
`403 REVIEW_FORBIDDEN` with `details.owner`. The latter occurs when another
annotator owns the winner. Handle other authorization failures through the
usual access-error flow. Never retry a rejected first save as a headerless PUT.

Only a single wildcard is supported on this PUT. Combining it with `If-Match`,
repeating the field, or supplying any other value returns `400 INVALID_REVIEW_PRECONDITION`.
Without either header the existing upsert behavior applies:
an authorized editor may update an existing row, and overlapping inserts on the
unique `annotations.candidate_id` still return `409 REVIEW_CONFLICT` to the loser.

### 5.3 Rollout

| Phase | Client | Server |
|---|---|---|
| 1 (now) | unchanged | records identity and ownership; `If-Match` accepted if present |
| 2 | review UI sends `If-Match` and handles `412`/`409` | `If-Match` still optional; a write without it keeps today's last-write-wins and answers `X-Review-Precondition: optional` |
| 3 (after the Beta demo) | — | `If-Match` **required** for updates to an existing decision; missing header → `428 PRECONDITION_REQUIRED` |

Phase 1 is safe on its own and closes attribution and ownership. Phase 3 is what actually removes
silent overwrites; the UI must ship first so it does not break the current screens.

**Implemented 2026-12-09:** phases 1 and 2. A save (or delete) carrying a matching `ETag` succeeds and
returns the next one; a stale one is refused with `412 REVIEW_STALE_WRITE` and the winner in
`details.current`. Without the header the write keeps the old last-write-wins behaviour and the
response says `X-Review-Precondition: optional`, so phase 3 can flip it to required once the UI sends
the header.

---

## 6. Error contract

All errors use the existing envelope: `{"code", "message", "details"}`.

| Status | Code | When | `details` |
|---|---|---|---|
| 400 | `INVALID_REVIEW_PRECONDITION` | unsupported or ambiguous create-only header (§5.2) | — |
| 401 | `UNAUTHENTICATED` | anonymous write on a dataset-owned candidate | — |
| 403 | `REVIEW_FORBIDDEN` | not the owner and no override role (§4) | `{"owner": "<reviewer display name>"}` when known |
| 404 | `CANDIDATE_NOT_FOUND` | unknown candidate, or no membership on its dataset | — |
| 409 | `REVIEW_CONFLICT` | headerless first review lost an insert race | `{"current": <AnnotationOut>}` |
| 412 | `REVIEW_STALE_WRITE` | `If-Match` did not match, the decision it names no longer exists, or create-only PUT found a decision | `{"current": <AnnotationOut>}` or `{"current": null}` |
| 422 | `INVALID_CORRECTED_INTERVAL` | bounds outside the video or `end <= start` | `{"message"}` (existing behaviour) |

---

## 7. Export semantics

The following rules define the confirmed export contract:

- The export contains the **latest saved decision only**. There is no review history in the archive.
- `final.start_seconds` / `final.end_seconds` are the corrected bounds when the annotator set them,
  otherwise the model proposal. `proposal` and `corrected` are both kept, so the original is never lost.
- `reviewed_at` is the row's `updated_at`.
- The export must **not include the annotator's name** (the reviewer's full name/display name).
- A cleared decision exports as `unreviewed`, and is excluded unless the export was requested with
  `include_unreviewed=true`. **A cleared decision is never exported as a rejection.**
- The export is a snapshot taken when the job runs. Editing a decision afterwards does not modify an
  archive that already exists.

**D3 confirmed:** the export contains the latest saved decision only; review history is not included.

---

## 8. Compatibility and migration

- **`payload.reviewer`** stays in `AnnotationUpsert` for one release and is ignored when a session
  exists. Removing it from the schema is a separate change once the UI no longer sends it.
- **Migration**: two revisions. `e7c1a4d9b2f6` adds `annotations.reviewer_user_id`; `f3c8b1a6d4e2`
  attaches the `users.id` foreign key, widens `annotations.reviewer` to 200 characters and adds
  `candidates.review_version`. They are split on purpose: the first one may already be applied to a
  database, and rewriting a revision alembic has recorded would make it skip the new work. Existing
  rows keep `NULL` as the owner. A one-off backfill can match the stored `reviewer` text against
  `users.full_name` / `users.email` where the match is unique; anything ambiguous stays `NULL` and
  becomes "unowned" (§4).
- **Legacy project-owned candidates** keep their current open behaviour until the legacy path is
  retired; this contract does not widen or narrow it.
- **No change** to the candidate listing filters, the read authorization or the review UI layout (Gioele).
- Current exports include reviewer display names. Omitting them is an outstanding implementation change (§7). Whether to include reviewer email remains open.

---

## 9. Product Owner decisions (confirmed)

| ID | Confirmed position | Contract behaviour |
|---|---|---|
| **D1 — Reversible decisions** | A saved decision can be changed or cleared. | The decision owner may edit or clear their saved decision. |
| **D2 — Scoped overrides** | Administrators and Dataset Administrators can override another user's decision within their authority. | Overrides are authorized per candidate and dataset; annotators cannot override another user's decision. |
| **D3 — Export history** | Only the latest decision is retained/exported; no review history. | Exports contain the latest saved decision only. |
| **D4 — Unowned decisions** | Only privileged roles (Administrator or Dataset Administrator) can modify decisions without a recorded owner. | Annotators cannot modify unowned/legacy decisions. |
| **D5 — Reviewer identity** | Use the authenticated user's ID for ownership and full name for display. | `reviewer_user_id` determines ownership; the authenticated user's full name is the display value. |

**Formal confirmation — Judith, Product Owner, 10 Dec 2026:** D1–D5 and revised REV-5 are confirmed. See [Judith’s formal confirmation](https://github.com/aslsumen/DSD---VLM-Annotate/pull/91#issuecomment-7571246477).

**REV-5 approved.** The revised candidate-level ownership model is confirmed: multiple annotators may
review different candidates from one video, and each saved decision belongs to its owner. An owner
may edit or clear their decision; an Administrator or Dataset Administrator may override within
their authority. Permissions apply per candidate, not to the video as a whole.

**Export reviewer name — confirmed by Judith, Product Owner, 10 Dec 2026:** the annotator's name
must not be included in exports. D5's full-name requirement applies to display in the review UI;
ownership continues to use the authenticated user's ID.

---

## 10. Acceptance tests (required for the Beta evidence)

| # | Case | Expected |
|---|---|---|
| 1 | Annotator edits their own saved decision | `200`; verdict, interval and note updated; `reviewer_user_id` unchanged |
| 2 | Annotator edits another annotator's decision | `403 REVIEW_FORBIDDEN`; database unchanged |
| 3 | Annotator deletes another annotator's decision | `403`; the decision is still there |
| 4 | Approved override (role per D2) | `200`; the override is recorded, the display name changes |
| 5 | Two competing writes with the same `If-Match` | exactly one `200`; the other `412`; the first decision is intact |
| 6 | Two first reviews of the same candidate | winner `200`; losing create-only PUT `412` for an authorized editor or `403 REVIEW_FORBIDDEN` for another annotator; losing headerless insert `409` |
| 7 | Unowned legacy row, annotator vs `dataset_admin` | `403` / `200` (per D4) |
| 8 | Clear a decision, then export | the candidate is `unreviewed` and excluded by default |
| 9 | Edit the interval, then export | `final` equals the corrected interval; `proposal` keeps the model output |

Tests 1, 2, 5 and 6 are the four the Beta plan requires (Gio, 6 Dec). They run against the existing
in-process fixtures; no GPU and no network.

**Backend QA, 10 Dec 2026 (#68).** On `032457b`, after both users read an
unreviewed candidate, a delayed dataset-admin PUT replaced the annotator's note
and owner and returned `200` with version 2. An overlapping insert returned
`409`. With create-only PUT, both timings returned `412` with the winner.
A fresh GET retained the winner's full annotation and ETag. The headerless
insert race still returned `409`. From `backend/`, run
`python -m pytest -q tests/test_review_ownership.py -k create_only` to repeat
these cases and the ownership, legacy, malformed-header and CORS checks.

---

## 11. Sequence

1. Record the PO decisions. Completed on 10 Dec 2026 (§9).
2. Backend: identity, `reviewer_user_id`, migration, annotator ownership, `403`/`409`. Phase 1.
3. Gioele: review UI sends `If-Match`, handles `412`/`409`, keeps the local draft on a rejected save.
4. Backend: `412` compare-and-swap, `ETag`, phase 3 (require the header).
5. Tests 1–9 in the Beta evidence; QA re-runs REV-3/5 from FAIL to PASS.
