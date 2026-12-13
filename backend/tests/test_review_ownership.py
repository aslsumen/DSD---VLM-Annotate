"""A review decision belongs to the reviewer who saved it (#68).

Covers the authorization matrix of docs/REVIEW_API_CONTRACT.md §4 and the
identity rule of §3.1: the session decides who writes and who owns a decision,
never the request body.  Cases 5 and 6 of §10 (two competing writes with the
same If-Match, and the 409 path) belong to the concurrency change and are not
covered here.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event

import pytest
from app import db
from app.models import Annotation, Candidate, Verdict
from sqlalchemy import delete, event, select, update
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    create_action,
    create_project,
    invite_user,
    upload_video,
)
from tests.test_dataset_authz import (
    _add_member,
    _cast,
    _create_dataset,
    _insert_candidates,
    _launch_search,
    _upload_dataset_video,
)

VERDICT = {"verdict": "true_positive"}


def _dataset_review(client):
    """A dataset with a ready video, a search, two candidates and three callers."""
    admin = bootstrap_admin(client)
    dataset = _create_dataset(client, admin["access_token"])
    video = _upload_dataset_video(client, dataset["id"], admin["access_token"])
    people = _cast(client, admin, dataset["id"])
    search = _launch_search(client, dataset["id"], admin["access_token"])
    candidates = _insert_candidates(
        search["videos"][0]["job_id"], video["id"], search["id"]
    )
    return admin, dataset, people, candidates


def _headers(people: dict, key: str) -> dict[str, str]:
    return auth_header(people[key]["token"])


def _put(client, candidate_id: int, headers: dict[str, str], **body) -> object:
    payload = {**VERDICT, **body}
    return client.put(
        f"/api/v1/candidates/{candidate_id}/annotation", json=payload, headers=headers
    )


def _project_candidate(client, name: str = "Legacy project") -> int:
    """A pre-cutover candidate: project-owned, so the legacy rules still apply."""
    project = create_project(client, name)
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"])
    job = client.post(
        f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]}
    )
    assert job.status_code == 202, job.text
    return _insert_candidates(job.json()["id"], video["id"], None)[0]


def _second_annotator(client, admin: dict, dataset_id: int) -> dict:
    invitation = invite_user(
        client, admin["access_token"], "bea@example.com", role="annotator"
    )
    session = accept_invitation(client, invitation["token"], "Bea Second Annotator")
    _add_member(client, dataset_id, admin["access_token"], session["user"]["id"])
    return {"token": session["access_token"], "user_id": session["user"]["id"]}


def test_annotator_can_change_and_clear_their_own_decision(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[0]
    headers = _headers(people, "annotator")

    saved = _put(auth_client, candidate_id, headers)
    assert saved.status_code == 200, saved.text
    annotation = saved.json()["annotation"]
    assert annotation["reviewer_user_id"] == people["annotator"]["user_id"]
    assert annotation["reviewer"] == "Ana Annotator"

    changed = _put(auth_client, candidate_id, headers, verdict="false_positive")
    assert changed.status_code == 200, changed.text
    assert changed.json()["annotation"]["verdict"] == "false_positive"
    assert changed.json()["annotation"]["reviewer_user_id"] == people["annotator"]["user_id"]

    cleared = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation", headers=headers
    )
    assert cleared.status_code == 204
    state = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert state.json()["review_state"] == "unreviewed"


def test_the_request_body_cannot_choose_the_reviewer(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    response = _put(
        auth_client,
        candidates[0],
        _headers(people, "annotator"),
        reviewer="Somebody Else",
    )
    assert response.status_code == 200, response.text
    annotation = response.json()["annotation"]
    assert annotation["reviewer"] == "Ana Annotator"
    assert annotation["reviewer_user_id"] == people["annotator"]["user_id"]


def test_another_annotator_cannot_change_or_delete_the_decision(auth_client) -> None:
    admin, dataset, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[0]
    saved = _put(auth_client, candidate_id, _headers(people, "annotator"))
    assert saved.status_code == 200, saved.text
    second = _second_annotator(auth_client, admin, dataset["id"])
    headers = auth_header(second["token"])

    refused = _put(auth_client, candidate_id, headers, verdict="false_positive")
    assert refused.status_code == 403
    assert refused.json()["code"] == "REVIEW_FORBIDDEN"
    assert refused.json()["details"]["owner"] == "Ana Annotator"

    refused_delete = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation", headers=headers
    )
    assert refused_delete.status_code == 403
    still = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert still.json()["review_state"] == "reviewed"
    assert still.json()["annotation"]["reviewer"] == "Ana Annotator"


def test_dataset_admin_override_is_recorded_as_the_new_owner(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[0]
    _put(auth_client, candidate_id, _headers(people, "annotator"))

    override = _put(
        auth_client,
        candidate_id,
        _headers(people, "dataset_admin"),
        verdict="false_positive",
        note="not the action we asked for",
    )
    assert override.status_code == 200, override.text
    annotation = override.json()["annotation"]
    assert annotation["reviewer"] == "Dana Dataset"
    assert annotation["reviewer_user_id"] == people["dataset_admin"]["user_id"]

    # The decision now belongs to the administrator who saved it last.
    again = _put(auth_client, candidate_id, _headers(people, "annotator"))
    assert again.status_code == 403


def test_administrator_may_override_any_decision(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[0]
    _put(auth_client, candidate_id, _headers(people, "annotator"))

    override = _put(auth_client, candidate_id, _headers(people, "admin"))
    assert override.status_code == 200, override.text
    assert override.json()["annotation"]["reviewer"] == "Admin"


def test_annotator_cannot_touch_an_unowned_legacy_decision(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[1]
    with db.SessionLocal() as session:
        session.add(
            Annotation(
                candidate_id=candidate_id,
                verdict=Verdict.true_positive,
                reviewer="Old Reviewer",
                note="saved before accounts existed",
            )
        )
        session.commit()

    refused = _put(auth_client, candidate_id, _headers(people, "annotator"))
    assert refused.status_code == 403
    assert refused.json()["code"] == "REVIEW_FORBIDDEN"

    override = _put(auth_client, candidate_id, _headers(people, "dataset_admin"))
    assert override.status_code == 200, override.text
    assert override.json()["annotation"]["reviewer_user_id"] == people["dataset_admin"]["user_id"]


def test_development_mode_keeps_the_existing_behaviour(client) -> None:
    """With authentication off there is no identity, so the body is still used."""
    project = create_project(client)
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"])
    job = client.post(
        f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]}
    )
    assert job.status_code == 202, job.text
    candidates = _insert_candidates(job.json()["id"], video["id"], None)

    saved = client.put(
        f"/api/v1/candidates/{candidates[0]}/annotation",
        json={"verdict": "true_positive", "reviewer": "Ana"},
    )
    assert saved.status_code == 200, saved.text
    annotation = saved.json()["annotation"]
    assert annotation["reviewer"] == "Ana"
    assert annotation["reviewer_user_id"] is None


# --------------------------------------------------------------------------- #
# Phase 2: stale-write protection (docs/REVIEW_API_CONTRACT.md §5.1)
# --------------------------------------------------------------------------- #


def _precondition(headers: dict[str, str], etag: str) -> dict[str, str]:
    return {**headers, "If-Match": etag}


def test_a_matching_precondition_is_accepted_and_the_etag_advances(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    first = _put(auth_client, candidates[0], headers)
    assert first.status_code == 200, first.text
    etag = first.headers["ETag"]
    assert etag.strip('"').isdigit()

    second = _put(
        auth_client,
        candidates[0],
        _precondition(headers, etag),
        verdict="false_positive",
    )
    assert second.status_code == 200, second.text
    assert second.json()["annotation"]["verdict"] == "false_positive"
    assert second.headers["ETag"] != etag


def test_a_stale_precondition_is_rejected_and_the_newer_decision_survives(
    auth_client,
) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    candidate_id = candidates[0]
    first = _put(auth_client, candidate_id, headers)
    stale_etag = first.headers["ETag"]

    newer = _put(auth_client, candidate_id, headers, verdict="false_positive")
    assert newer.status_code == 200, newer.text

    refused = _put(
        auth_client,
        candidate_id,
        _precondition(headers, stale_etag),
        verdict="true_positive",
        note="should not land",
    )
    assert refused.status_code == 412
    assert refused.json()["code"] == "REVIEW_STALE_WRITE"
    assert refused.json()["details"]["current"]["verdict"] == "false_positive"

    kept = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert kept.json()["annotation"]["verdict"] == "false_positive"
    assert kept.json()["annotation"]["note"] == ""


def test_deleting_with_a_stale_precondition_is_rejected(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    candidate_id = candidates[0]
    first = _put(auth_client, candidate_id, headers)
    stale_etag = first.headers["ETag"]
    current = _put(auth_client, candidate_id, _precondition(headers, stale_etag),
                   verdict="false_positive")
    assert current.status_code == 200, current.text

    refused = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation",
        headers=_precondition(headers, stale_etag),
    )
    assert refused.status_code == 412
    kept = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert kept.json()["review_state"] == "reviewed"

    cleared = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation",
        headers=_precondition(headers, current.headers["ETag"]),
    )
    assert cleared.status_code == 204
    assert (
        auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers).json()[
            "review_state"
        ]
        == "unreviewed"
    )


def test_a_save_without_a_precondition_keeps_working_and_says_so(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    saved = _put(auth_client, candidates[0], _headers(people, "annotator"))
    assert saved.status_code == 200, saved.text
    assert saved.headers["X-Review-Precondition"] == "optional"


def test_a_stale_save_cannot_resurrect_a_cleared_decision(auth_client) -> None:
    """Review finding: the token of a deleted decision must not re-create it."""
    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    candidate_id = candidates[0]
    saved = _put(auth_client, candidate_id, headers)
    etag = saved.headers["ETag"]

    cleared = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation",
        headers=_precondition(headers, etag),
    )
    assert cleared.status_code == 204, cleared.text

    refused = _put(auth_client, candidate_id, _precondition(headers, etag))
    assert refused.status_code == 412
    assert refused.json()["code"] == "REVIEW_STALE_WRITE"
    assert refused.json()["details"]["current"] is None

    state = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert state.json()["review_state"] == "unreviewed"


def test_the_detail_get_carries_the_current_etag(auth_client) -> None:
    """Review finding: reopening a decision after a reload needs the token."""
    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    candidate_id = candidates[0]
    saved = _put(auth_client, candidate_id, headers)

    detail = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.headers["ETag"] == saved.headers["ETag"]

    auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation",
        headers=_precondition(headers, saved.headers["ETag"]),
    )
    unreviewed = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert "ETag" not in unreviewed.headers


def test_a_headerless_delete_says_the_precondition_is_optional(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    candidate_id = candidates[0]
    _put(auth_client, candidate_id, headers)

    cleared = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation", headers=headers
    )
    assert cleared.status_code == 204
    assert cleared.headers["X-Review-Precondition"] == "optional"


def test_a_sessionless_legacy_save_clears_the_owner(auth_client) -> None:
    """Review finding: never pair a new display name with the previous owner id."""
    admin = bootstrap_admin(auth_client)
    candidate_id = _project_candidate(auth_client)
    signed = auth_client.put(
        f"/api/v1/candidates/{candidate_id}/annotation",
        json={"verdict": "true_positive"},
        headers=auth_header(admin["access_token"]),
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["annotation"]["reviewer_user_id"] == admin["user"]["id"]

    anonymous = auth_client.put(
        f"/api/v1/candidates/{candidate_id}/annotation",
        json={"verdict": "false_positive", "reviewer": "Old Client"},
    )
    assert anonymous.status_code == 200, anonymous.text
    annotation = anonymous.json()["annotation"]
    assert annotation["reviewer_user_id"] is None
    assert annotation["reviewer"] == "Old Client"


def test_each_save_gets_a_distinct_validator_even_if_the_clock_repeats(
    auth_client, monkeypatch
) -> None:
    """Review finding: the ETag cannot depend on a clock that may not move."""
    from app.api import candidates as candidates_api

    frozen = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(candidates_api, "utcnow", lambda: frozen)
    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    candidate_id = candidates[0]

    first = _put(auth_client, candidate_id, headers)
    assert first.status_code == 200, first.text
    first_annotation = first.json()["annotation"]
    assert first_annotation["created_at"] == first_annotation["updated_at"]

    second = _put(auth_client, candidate_id, headers, verdict="false_positive")
    assert second.status_code == 200, second.text
    assert second.headers["ETag"] != first.headers["ETag"]

    # Delete and re-create under the same frozen clock: the replacement must not
    # inherit a validator a deleted decision already handed out.
    current_etag = second.headers["ETag"]
    cleared = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation",
        headers=_precondition(headers, current_etag),
    )
    assert cleared.status_code == 204, cleared.text

    recreated = _put(auth_client, candidate_id, headers)
    assert recreated.status_code == 200, recreated.text
    replacement_etag = recreated.headers["ETag"]
    assert replacement_etag != current_etag

    refused = _put(auth_client, candidate_id, _precondition(headers, current_etag))
    assert refused.status_code == 412
    assert refused.json()["code"] == "REVIEW_STALE_WRITE"

    kept = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert kept.headers["ETag"] == replacement_etag
    assert kept.json()["annotation"]["verdict"] == "true_positive"


def test_a_signed_in_annotator_can_edit_and_clear_a_legacy_decision(auth_client) -> None:
    """Review finding: the legacy project contract still allows 200 and 204."""
    admin = bootstrap_admin(auth_client)
    candidate_id = _project_candidate(auth_client)
    with db.SessionLocal() as session:
        session.add(
            Annotation(
                candidate_id=candidate_id,
                verdict=Verdict.true_positive,
                reviewer="Old Reviewer",
            )
        )
        session.commit()

    invitation = invite_user(
        auth_client, admin["access_token"], "legacy@example.com", role="annotator"
    )
    session = accept_invitation(auth_client, invitation["token"], "Legacy Annotator")
    headers = auth_header(session["access_token"])

    edited = _put(auth_client, candidate_id, headers, verdict="false_positive")
    assert edited.status_code == 200, edited.text
    assert edited.json()["annotation"]["reviewer"] == "Legacy Annotator"

    cleared = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation", headers=headers
    )
    assert cleared.status_code == 204, cleared.text


def test_a_conditional_save_whose_decision_is_cleared_underneath_returns_412(
    auth_client, monkeypatch
) -> None:
    """Review finding: read -> DELETE -> write must answer 412 with a null current."""
    from app.api import candidates as candidates_api

    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    candidate_id = candidates[0]
    saved = _put(auth_client, candidate_id, headers)
    stale_etag = saved.headers["ETag"]

    original = candidates_api._enforce_review_ownership
    state = {"cleared": False}

    def clear_underneath(session, principal, candidate, annotation):
        original(session, principal, candidate, annotation)
        if annotation is not None and not state["cleared"]:
            state["cleared"] = True
            session.execute(delete(Annotation).where(Annotation.id == annotation.id))
            session.execute(
                update(Candidate)
                .where(Candidate.id == candidate.id)
                .values(review_version=Candidate.review_version + 1)
            )
            session.commit()

    monkeypatch.setattr(candidates_api, "_enforce_review_ownership", clear_underneath)

    refused = _put(auth_client, candidate_id, _precondition(headers, stale_etag))
    assert refused.status_code == 412, refused.text
    assert refused.json()["code"] == "REVIEW_STALE_WRITE"
    assert refused.json()["details"]["current"] is None

    state_after = auth_client.get(
        f"/api/v1/candidates/{candidate_id}", headers=headers
    )
    assert state_after.json()["review_state"] == "unreviewed"


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_review_response_reads_one_version(auth_client, method):
    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[0]
    headers = _headers(people, "annotator")
    first = _put(auth_client, candidate_id, headers, note="original")
    assert first.status_code == 200
    path = f"/api/v1/candidates/{candidate_id}"
    selected, resume = Event(), Event()
    # GET has one candidate read. PUT first reads for authorization and then
    # reads again after commit to build its response.
    reads_remaining = 1 if method == "GET" else 2

    def after_select(conn, cursor, statement, params, context, many):
        nonlocal reads_remaining
        if selected.is_set() or not statement.startswith("SELECT candidates.id"):
            return
        reads_remaining -= 1
        if reads_remaining == 0:
            selected.set()
            assert resume.wait(10)

    event.listen(db.engine, "after_cursor_execute", after_select)
    try:
        with ThreadPoolExecutor(1) as pool:
            if method == "GET":
                pending = pool.submit(auth_client.get, path, headers=headers)
                prior = (first.json()["review_version"], "original")
            else:
                pending = pool.submit(_put, auth_client, candidate_id, headers, note="edited")
                prior = (first.json()["review_version"] + 1, "edited")
            try:
                assert selected.wait(10)
                newer = _put(auth_client, candidate_id, headers, note="concurrent")
                assert newer.status_code == 200
            finally:
                resume.set()
            response = pending.result()
    finally:
        event.remove(db.engine, "after_cursor_execute", after_select)

    assert response.status_code == 200
    body = response.json()
    assert response.headers["etag"] == f'"{body["review_version"]}"'
    assert (body["review_version"], body["annotation"]["note"]) in (
        prior, (newer.json()["review_version"], "concurrent"),
    )


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_candidate_scoped_mutation_rolls_back_after_row_id_reuse(auth_client, method):
    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id, other_id = candidates[:2]
    headers = _headers(people, "annotator")
    path = f"/api/v1/candidates/{candidate_id}"
    saved = _put(auth_client, candidate_id, headers)
    assert saved.status_code == 200
    with db.SessionLocal() as session:
        original_id = session.scalar(
            select(Annotation.id).where(Annotation.candidate_id == candidate_id)
        )

    paused, resume = Event(), Event()

    def before_execute(conn, clause, multiparams, params, options):
        if not (clause.is_update or clause.is_delete):
            return
        if clause.table.name == "annotations":
            # Never execute an unscoped mutation, even against this fixture.
            assert "annotations.candidate_id =" in str(clause.whereclause)
        if clause.table.name == "candidates" and not paused.is_set():
            paused.set()
            assert resume.wait(10)

    event.listen(db.engine, "before_execute", before_execute)
    try:
        with ThreadPoolExecutor(1) as pool:
            if method == "PUT":
                pending = pool.submit(_put, auth_client, candidate_id, headers, note="draft")
            else:
                pending = pool.submit(auth_client.delete, path + "/annotation", headers=headers)
            try:
                assert paused.wait(10)
                assert auth_client.delete(path + "/annotation", headers=headers).status_code == 204
                other = _put(auth_client, other_id, headers, note="other candidate")
                assert other.status_code == 200
                with db.SessionLocal() as session:
                    reused_id = session.scalar(
                        select(Annotation.id).where(Annotation.candidate_id == other_id)
                    )
                assert reused_id == original_id
            finally:
                resume.set()
            response = pending.result()
    finally:
        event.remove(db.engine, "before_execute", before_execute)

    if method == "PUT":
        assert response.status_code == 409
        assert response.json()["code"] == "REVIEW_CONFLICT"
    else:
        assert response.status_code == 204
    cleared = auth_client.get(path, headers=headers).json()
    assert cleared["annotation"] is None
    assert cleared["review_version"] == saved.json()["review_version"] + 1
    kept = auth_client.get(f"/api/v1/candidates/{other_id}", headers=headers).json()
    assert kept["review_version"] == other.json()["review_version"]
    assert kept["annotation"] == other.json()["annotation"]


@pytest.mark.parametrize(
    ("overlap", "create_only", "loser", "status"),
    [
        (False, True, "dataset_admin", 412),
        (True, True, "dataset_admin", 412),
        (True, False, "dataset_admin", 409),
        (True, True, "second_annotator", 403),
    ],
    ids=["delayed", "overlapping", "headerless-race", "two-annotators"],
)
def test_create_only_preserves_first_decision(auth_client, monkeypatch, overlap, create_only, loser, status):
    from app.api import candidates as candidates_api

    admin, dataset, people, candidates = _dataset_review(auth_client)
    if loser == "second_annotator":
        people[loser] = _second_annotator(auth_client, admin, dataset["id"])
    candidate_id = candidates[0]
    path = f"/api/v1/candidates/{candidate_id}"
    first = {**_headers(people, "annotator"), "If-None-Match": "*"}
    second = {**_headers(people, loser), "If-None-Match": "*"}
    if not create_only:
        del second["If-None-Match"]
    for headers in (first, second):
        assert auth_client.get(path, headers=headers).json()["annotation"] is None

    selected, resume = Event(), Event()
    original = candidates_api._enforce_review_ownership

    def pause_after_read(session, principal, candidate, annotation):
        original(session, principal, candidate, annotation)
        if overlap and annotation is None and principal.user.id == people[loser]["user_id"]:
            selected.set()
            assert resume.wait(10)

    monkeypatch.setattr(candidates_api, "_enforce_review_ownership", pause_after_read)
    with ThreadPoolExecutor(1) as pool:
        if overlap:
            pending = pool.submit(_put, auth_client, candidate_id, second, note="late")
        try:
            if overlap:
                assert selected.wait(10)
            saved = _put(auth_client, candidate_id, first, note="winner")
            assert saved.status_code == 200, saved.text
        finally:
            resume.set()
        refused = pending.result() if overlap else _put(auth_client, candidate_id, second, note="late")

    assert refused.status_code == status, refused.text
    winner = saved.json()["annotation"]
    assert winner["reviewer_user_id"] == people["annotator"]["user_id"]
    if status == 403:
        assert refused.json()["code"] == "REVIEW_FORBIDDEN"
        assert refused.json()["details"] == {"owner": winner["reviewer"]}
    else:
        assert refused.json()["code"] == ("REVIEW_STALE_WRITE" if create_only else "REVIEW_CONFLICT")
        assert refused.json()["details"]["current"] == winner
    kept = auth_client.get(path, headers=first)
    assert kept.json()["annotation"] == winner
    assert kept.json()["review_version"] == saved.json()["review_version"]
    assert kept.headers["etag"] == saved.headers["etag"]
    assert "X-Review-Precondition" not in saved.headers


def test_create_only_respects_dataset_authorization(auth_client):
    _, _, people, candidates = _dataset_review(auth_client)
    saved = _put(auth_client, candidates[0], _headers(people, "dataset_admin"))
    assert saved.status_code == 200
    for role, status in [("annotator", 403), ("outsider", 404)]:
        refused = _put(auth_client, candidates[0], {
            **_headers(people, role), "If-None-Match": "*",
        })
        assert refused.status_code == status
        assert "current" not in (refused.json()["details"] or {})


def test_create_only_legacy_and_invalid_headers(client):
    candidate_id = _project_candidate(client)
    path = f"/api/v1/candidates/{candidate_id}"
    for headers in [
        [("If-None-Match", 'W/"1"')],
        [("If-None-Match", "")],
        [("If-None-Match", "*, *")],
        [("If-None-Match", "*"), ("If-None-Match", "*")],
        [("If-None-Match", "*"), ("If-Match", '"1"')],
    ]:
        refused = client.put(path + "/annotation", json=VERDICT, headers=headers)
        assert refused.status_code == 400
        assert refused.json()["code"] == "INVALID_REVIEW_PRECONDITION"
    assert client.get(path).json()["review_version"] == 0
    headers = {"If-None-Match": "*"}
    first = _put(client, candidate_id, headers, reviewer="Legacy")
    assert first.status_code == 200
    assert first.json()["annotation"]["reviewer"] == "Legacy"
    assert _put(client, candidate_id, headers).status_code == 412
    edited = _put(client, candidate_id, {}, note="unconditional")
    assert edited.status_code == 200
    assert edited.headers["X-Review-Precondition"] == "optional"
    assert client.delete(path + "/annotation", headers={"If-Match": edited.headers["etag"]}).status_code == 204
    recreated = _put(client, candidate_id, headers)
    assert recreated.status_code == 200
    assert recreated.json()["review_version"] == 4


def test_create_only_cors_preflight(client):
    response = client.options("/api/v1/candidates/1/annotation", headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "authorization,content-type,if-none-match",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "if-none-match" in response.headers["access-control-allow-headers"].lower()
