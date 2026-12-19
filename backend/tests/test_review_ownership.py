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


def _project_candidate(client, token: str | None = None, name: str = "Legacy project") -> int:
    """A pre-cutover project candidate; managers need a session under auth."""
    headers = auth_header(token) if token else None
    project = create_project(client, name, headers=headers)
    action = create_action(client, project["id"], headers=headers)
    video = upload_video(client, project["id"], headers=headers)
    job = client.post(
        f"/api/v1/videos/{video['id']}/jobs",
        json={"action_id": action["id"]},
        headers=headers,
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


def test_another_annotator_gets_an_independent_decision(auth_client) -> None:
    admin, dataset, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[0]
    saved = _put(auth_client, candidate_id, _headers(people, "annotator"))
    assert saved.status_code == 200, saved.text
    second = _second_annotator(auth_client, admin, dataset["id"])
    headers = auth_header(second["token"])

    # Before reviewing, the second annotator sees the candidate as unreviewed
    # and cannot see the first annotator's verdict.
    before = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert before.status_code == 200
    assert before.json()["review_state"] == "unreviewed"
    assert before.json()["annotation"] is None
    assert "ETag" not in before.headers

    own = _put(auth_client, candidate_id, headers, verdict="false_positive", note="B's view")
    assert own.status_code == 200, own.text
    assert own.json()["annotation"]["reviewer_user_id"] == second["user_id"]
    assert own.json()["annotation"]["verdict"] == "false_positive"
    assert own.json()["review_version"] == 1

    # Both rows coexist; each caller still sees only their own decision.
    with db.SessionLocal() as session:
        rows = list(
            session.scalars(select(Annotation).where(Annotation.candidate_id == candidate_id))
        )
        assert len(rows) == 2
        assert {row.reviewer_user_id for row in rows} == {
            people["annotator"]["user_id"],
            second["user_id"],
        }
    mine = auth_client.get(
        f"/api/v1/candidates/{candidate_id}", headers=_headers(people, "annotator")
    )
    assert mine.json()["annotation"]["verdict"] == "true_positive"
    assert mine.json()["annotation"]["reviewer_user_id"] == people["annotator"]["user_id"]

    # Clearing B's decision never removes A's row.
    cleared = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation", headers=headers
    )
    assert cleared.status_code == 204
    after_clear = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers)
    assert after_clear.json()["review_state"] == "unreviewed"
    assert after_clear.json()["annotation"] is None
    a_still = auth_client.get(
        f"/api/v1/candidates/{candidate_id}", headers=_headers(people, "annotator")
    )
    assert a_still.json()["annotation"]["verdict"] == "true_positive"


def test_dataset_admin_reviews_independently_not_by_overwriting(auth_client) -> None:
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

    # The annotator's own decision is untouched and still editable.
    again = _put(
        auth_client,
        candidate_id,
        _headers(people, "annotator"),
        verdict="true_positive",
        note="Ana keeps editing her own row",
    )
    assert again.status_code == 200, again.text
    assert again.json()["annotation"]["reviewer_user_id"] == people["annotator"]["user_id"]
    admin_view = auth_client.get(
        f"/api/v1/candidates/{candidate_id}", headers=_headers(people, "dataset_admin")
    )
    assert admin_view.json()["annotation"]["verdict"] == "false_positive"


def test_administrator_may_override_any_decision(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[0]
    _put(auth_client, candidate_id, _headers(people, "annotator"))

    override = _put(auth_client, candidate_id, _headers(people, "admin"))
    assert override.status_code == 200, override.text
    assert override.json()["annotation"]["reviewer"] == "Admin"


def test_annotator_gets_own_row_beside_an_unowned_legacy_decision(auth_client) -> None:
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

    before = auth_client.get(
        f"/api/v1/candidates/{candidate_id}", headers=_headers(people, "annotator")
    )
    assert before.json()["review_state"] == "unreviewed"
    assert before.json()["annotation"] is None

    own = _put(auth_client, candidate_id, _headers(people, "annotator"))
    assert own.status_code == 200, own.text
    assert own.json()["annotation"]["reviewer_user_id"] == people["annotator"]["user_id"]
    with db.SessionLocal() as session:
        rows = list(
            session.scalars(select(Annotation).where(Annotation.candidate_id == candidate_id))
        )
        assert len(rows) == 2
        legacy = [row for row in rows if row.reviewer_user_id is None]
        assert len(legacy) == 1 and legacy[0].reviewer == "Old Reviewer"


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


def test_a_sessionless_legacy_save_is_rejected_under_auth(auth_client) -> None:
    """The old anonymous project write is closed; the stored owner is unchanged."""
    admin = bootstrap_admin(auth_client)
    candidate_id = _project_candidate(auth_client, admin["access_token"])
    signed = auth_client.put(
        f"/api/v1/candidates/{candidate_id}/annotation",
        json={"verdict": "true_positive"},
        headers=auth_header(admin["access_token"]),
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["annotation"]["reviewer_user_id"] == admin["user"]["id"]
    etag = signed.headers["ETag"]

    anonymous = auth_client.put(
        f"/api/v1/candidates/{candidate_id}/annotation",
        json={"verdict": "false_positive", "reviewer": "Old Client"},
    )
    assert anonymous.status_code == 401, anonymous.text
    assert anonymous.json()["code"] == "UNAUTHENTICATED"
    # There is no GET annotation route; read the candidate to confirm the row survived.
    detail = auth_client.get(
        f"/api/v1/candidates/{candidate_id}", headers=auth_header(admin["access_token"])
    )
    assert detail.status_code == 200, detail.text
    assert detail.headers["ETag"] == etag
    assert detail.json()["annotation"]["reviewer_user_id"] == admin["user"]["id"]
    assert detail.json()["annotation"]["verdict"] == "true_positive"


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


def test_a_signed_in_manager_can_edit_and_clear_a_legacy_decision(auth_client) -> None:
    """Signed-in managers retain the legacy edit/clear contract."""
    admin = bootstrap_admin(auth_client)
    candidate_id = _project_candidate(auth_client, admin["access_token"])
    with db.SessionLocal() as session:
        session.add(
            Annotation(
                candidate_id=candidate_id,
                verdict=Verdict.true_positive,
                reviewer="Old Reviewer",
            )
        )
        session.commit()

    headers = auth_header(admin["access_token"])

    edited = _put(auth_client, candidate_id, headers, verdict="false_positive")
    assert edited.status_code == 200, edited.text
    assert edited.json()["annotation"]["reviewer_user_id"] == admin["user"]["id"]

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
def test_mutating_one_candidate_leaves_other_pair_versions_intact(auth_client, method):
    """The per-reviewer clock is scoped to one candidate; other candidates never move."""
    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id, other_id = candidates[:2]
    headers = _headers(people, "annotator")
    saved = _put(auth_client, candidate_id, headers, note="first")
    assert saved.status_code == 200
    other = _put(auth_client, other_id, headers, note="other candidate")
    assert other.status_code == 200
    other_etag = other.headers["ETag"]

    if method == "PUT":
        response = _put(auth_client, candidate_id, headers, note="edited")
        assert response.status_code == 200
        expected_version = saved.json()["review_version"] + 1
    else:
        response = auth_client.delete(
            f"/api/v1/candidates/{candidate_id}/annotation", headers=headers
        )
        assert response.status_code == 204
        expected_version = saved.json()["review_version"] + 1

    changed = auth_client.get(f"/api/v1/candidates/{candidate_id}", headers=headers).json()
    if method == "PUT":
        assert changed["annotation"]["note"] == "edited"
    else:
        assert changed["annotation"] is None
    assert changed["review_version"] == expected_version
    kept = auth_client.get(f"/api/v1/candidates/{other_id}", headers=headers)
    assert kept.headers["ETag"] == other_etag
    assert kept.json()["review_version"] == other.json()["review_version"]
    assert kept.json()["annotation"]["note"] == "other candidate"


def test_independent_annotators_create_same_candidate_without_collision(auth_client) -> None:
    """Create-only on candidate C for reviewer B is not blocked by reviewer A."""
    admin, dataset, people, candidates = _dataset_review(auth_client)
    second = _second_annotator(auth_client, admin, dataset["id"])
    candidate_id = candidates[0]
    path = f"/api/v1/candidates/{candidate_id}"
    first = _put(
        auth_client,
        candidate_id,
        {**_headers(people, "annotator"), "If-None-Match": "*"},
        note="A winner",
    )
    other = _put(
        auth_client,
        candidate_id,
        {**auth_header(second["token"]), "If-None-Match": "*"},
        verdict="false_positive",
        note="B winner",
    )
    assert first.status_code == 200, first.text
    assert other.status_code == 200, other.text
    assert first.json()["review_version"] == 1
    assert other.json()["review_version"] == 1
    assert first.headers["ETag"] == other.headers["ETag"] == '"1"'
    assert first.json()["annotation"]["reviewer_user_id"] == people["annotator"]["user_id"]
    assert other.json()["annotation"]["reviewer_user_id"] == second["user_id"]
    with db.SessionLocal() as session:
        assert len(
            list(
                session.scalars(select(Annotation).where(Annotation.candidate_id == candidate_id))
            )
        ) == 2
    assert auth_client.get(path, headers=auth_header(second["token"])).json()["annotation"]["note"] == "B winner"


@pytest.mark.parametrize(
    ("create_only", "status", "code"),
    [(True, 412, "REVIEW_STALE_WRITE"), (False, 409, "REVIEW_CONFLICT")],
    ids=["overlapping-create-only", "headerless-race"],
)
def test_same_reviewer_first_save_race_keeps_one_row(
    auth_client, monkeypatch, create_only, status, code
) -> None:
    """Two first saves by the *same* reviewer cannot overwrite one another silently."""
    from app.api import candidates as candidates_api

    _, _, people, candidates = _dataset_review(auth_client)
    candidate_id = candidates[0]
    headers = _headers(people, "annotator")
    request_headers = {**headers, "If-None-Match": "*"} if create_only else dict(headers)
    original = candidates_api._enforce_review_ownership

    def inject_winner(session, principal, candidate, annotation):
        original(session, principal, candidate, annotation)
        if annotation is None and principal.user is not None:
            # A racing first save from the same reviewer lands between this
            # request's read and its write.  It uses the same session so the
            # SQLite snapshot is refreshed and our insert really hits the
            # composite unique constraint.
            now = datetime.now(UTC)
            session.add(
                Annotation(
                    candidate_id=candidate.id,
                    reviewer_user_id=principal.user.id,
                    reviewer=principal.user.full_name,
                    verdict=Verdict.true_positive,
                    note="winner",
                    review_version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()

    monkeypatch.setattr(candidates_api, "_enforce_review_ownership", inject_winner)
    refused = _put(auth_client, candidate_id, request_headers, note="late")

    assert refused.status_code == status, refused.text
    assert refused.json()["code"] == code
    current = refused.json()["details"]["current"]
    assert current["note"] == "winner"
    assert current["reviewer_user_id"] == people["annotator"]["user_id"]
    with db.SessionLocal() as session:
        rows = list(
            session.scalars(select(Annotation).where(Annotation.candidate_id == candidate_id))
        )
        assert len(rows) == 1 and rows[0].note == "winner"
        assert rows[0].review_version == 1


def test_create_only_respects_dataset_authorization(auth_client):
    _, _, people, candidates = _dataset_review(auth_client)
    saved = _put(auth_client, candidates[0], _headers(people, "dataset_admin"))
    assert saved.status_code == 200
    # Another member reviews independently (200 with their own row); an
    # outsider still fails closed before any annotation is read or written.
    annotator = _put(auth_client, candidates[0], {
        **_headers(people, "annotator"), "If-None-Match": "*",
    })
    assert annotator.status_code == 200, annotator.text
    assert annotator.json()["annotation"]["reviewer_user_id"] == people["annotator"]["user_id"]
    refused = _put(auth_client, candidates[0], {
        **_headers(people, "outsider"), "If-None-Match": "*",
    })
    assert refused.status_code == 404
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
