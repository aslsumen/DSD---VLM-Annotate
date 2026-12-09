"""A review decision belongs to the reviewer who saved it (#68).

Covers the authorization matrix of docs/REVIEW_API_CONTRACT.md §4 and the
identity rule of §3.1: the session decides who writes and who owns a decision,
never the request body.  Cases 5 and 6 of §10 (two competing writes with the
same If-Match, and the 409 path) belong to the concurrency change and are not
covered here.
"""

from __future__ import annotations

from app import db
from app.models import Annotation, Verdict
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
