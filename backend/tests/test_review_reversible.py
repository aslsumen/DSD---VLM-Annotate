"""Review decisions are reversible: a reviewer may change or clear any decision."""

from __future__ import annotations

from tests.conftest import create_action, create_project, upload_video


def _candidates(client, worker):
    project = create_project(client, "Reversible review")
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"])
    job = client.post(f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]}).json()
    assert worker.run_once() is True
    candidates = client.get(f"/api/v1/jobs/{job['id']}/candidates").json()
    assert candidates
    return project, candidates


def _annotate(client, candidate_id: int, verdict: str, reviewer: str, note: str = ""):
    return client.put(
        f"/api/v1/candidates/{candidate_id}/annotation",
        json={
            "verdict": verdict,
            "reviewer": reviewer,
            "note": note,
            "corrected_start_seconds": 100.0,
            "corrected_end_seconds": 105.0,
        },
    )


def test_review_decision_can_change_verdict_and_reviewer(client, worker) -> None:
    project, candidates = _candidates(client, worker)
    candidate_id = candidates[0]["id"]

    first = _annotate(client, candidate_id, "true_positive", "reviewer-a", "first pass")
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["review_state"] == "reviewed"
    assert first_body["annotation"]["verdict"] == "true_positive"
    assert first_body["annotation"]["reviewer"] == "reviewer-a"

    # No 403/409: a second decision replaces the first, including reviewer and note.
    second = _annotate(client, candidate_id, "false_positive", "reviewer-b", "second pass")
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["review_state"] == "reviewed"
    assert body["annotation"]["verdict"] == "false_positive"
    assert body["annotation"]["reviewer"] == "reviewer-b"
    assert body["annotation"]["note"] == "second pass"
    assert body["annotation"]["updated_at"] >= body["annotation"]["created_at"]

    # The project counters follow the current decision, not a historical one.
    stats = client.get(f"/api/v1/projects/{project['id']}/stats").json()
    assert stats["reviewed_total"] == 1
    assert stats["true_positive_total"] == 0
    assert stats["false_positive_total"] == 1

    # Reverting to pending is allowed too and updates the same counters.
    cleared = client.delete(f"/api/v1/candidates/{candidate_id}/annotation")
    assert cleared.status_code == 204
    reset = client.get(f"/api/v1/candidates/{candidate_id}").json()
    assert reset["review_state"] == "unreviewed"
    assert reset["annotation"] is None
    stats = client.get(f"/api/v1/projects/{project['id']}/stats").json()
    assert stats["reviewed_total"] == 0
    assert stats["unreviewed_total"] == len(candidates)
