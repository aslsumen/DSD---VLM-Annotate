"""Independent per-reviewer annotations, ETags, filters and consolidated exports."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import UTC, datetime

from app import db
from app.models import Annotation, AnnotationClock, Candidate, JobKind
from app.worker import JobWorker
from sqlalchemy import select, update
from tests.conftest import auth_header
from tests.test_review_ownership import (
    _dataset_review,
    _headers,
    _put,
    _second_annotator,
)


def _auth_worker(client) -> JobWorker:
    app = client.app
    return JobWorker(
        app.state.settings,
        storage=app.state.storage,
        probe=app.state.probe,
        extractor=app.state.extractor,
        # Only the export lane: the fixture's queued candidate job must not
        # replace the candidates it inserted directly for this test.
        kinds=frozenset({JobKind.dataset_export}),
    )


def _export_as_admin(client, dataset_id: int, token: str) -> tuple[dict, dict, list[dict], str]:
    # Rejected candidates too: the latest decision may be a rejection (EXP-2).
    created = client.post(
        f"/api/v1/datasets/{dataset_id}/exports",
        json={"include_rejected": True},
        headers=auth_header(token),
    )
    assert created.status_code == 202, created.text
    export_id = created.json()["export"]["id"]
    worker = _auth_worker(client)
    # Other jobs of the fixture (its queued candidate job) may be ahead in the
    # queue; drain until this export is ready.
    for _ in range(6):
        if not worker.run_once():
            break
        status = client.get(f"/api/v1/exports/{export_id}", headers=auth_header(token))
        if status.status_code == 200 and status.json()["status"] == "ready":
            break
    download = client.get(
        f"/api/v1/exports/{export_id}/download", headers=auth_header(token)
    )
    assert download.status_code == 200, download.text
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        openlabel = json.loads(archive.read("openlabel.json"))
        rows = list(csv.DictReader(io.StringIO(archive.read("labels.csv").decode())))
        raw = "\n".join(
            archive.read(name).decode(errors="replace")
            for name in ("manifest.json", "labels.csv", "openlabel.json", "README.txt")
        )
    return manifest, openlabel, rows, raw


def test_two_annotators_are_isolated_in_reads_filters_and_counts(auth_client) -> None:
    admin, dataset, people, candidates = _dataset_review(auth_client)
    second = _second_annotator(auth_client, admin, dataset["id"])
    ana = _headers(people, "annotator")
    bea = auth_header(second["token"])
    first, other = candidates[:2]
    search_id = auth_client.get(
        f"/api/v1/candidates/{first}", headers=ana
    ).json()["search_id"]

    saved_a = _put(auth_client, first, ana, note="Ana's decision")
    assert saved_a.status_code == 200
    assert saved_a.headers["ETag"] == '"1"'

    # B sees the same candidate as unreviewed, with no leaked verdict or ETag.
    read_b = auth_client.get(f"/api/v1/candidates/{first}", headers=bea)
    assert read_b.status_code == 200
    assert read_b.json()["review_state"] == "unreviewed"
    assert read_b.json()["annotation"] is None
    assert read_b.json()["review_version"] == 0
    assert "ETag" not in read_b.headers
    assert "Ana" not in read_b.text

    # Lists and filters are scoped to the caller's own annotation.
    for headers, reviewed, unreviewed in (
        (ana, [first], [other]),
        (bea, [], [first, other]),
        (auth_header(admin["access_token"]), [], [first, other]),
    ):
        seen = auth_client.get(
            f"/api/v1/searches/{search_id}/candidates?review_state=reviewed",
            headers=headers,
        )
        assert seen.status_code == 200
        assert [row["id"] for row in seen.json()] == reviewed
        unseen = auth_client.get(
            f"/api/v1/searches/{search_id}/candidates?review_state=unreviewed",
            headers=headers,
        )
        assert [row["id"] for row in unseen.json()] == unreviewed
        for row in seen.json() + unseen.json():
            if headers is bea or headers is not ana:
                assert row["annotation"] is None

    # Search counters are the caller's own progress too.
    for headers, total in ((ana, 1), (bea, 0), (auth_header(admin["access_token"]), 0)):
        detail = auth_client.get(f"/api/v1/searches/{search_id}", headers=headers)
        assert detail.json()["reviewed_total"] == total

    # B saves an independent opposite verdict with the same starting ETag.
    saved_b = _put(
        auth_client, first, bea, verdict="false_positive", note="Bea's decision"
    )
    assert saved_b.status_code == 200, saved_b.text
    assert saved_b.headers["ETag"] == '"1"'
    assert saved_b.json()["annotation"]["reviewer_user_id"] == second["user_id"]
    assert auth_client.get(f"/api/v1/searches/{search_id}", headers=bea).json()[
        "reviewed_total"
    ] == 1
    assert auth_client.get(f"/api/v1/candidates/{first}", headers=ana).json()[
        "annotation"
    ]["note"] == "Ana's decision"

    # A updates its row; B's ETag remains valid for B's row and vice versa.
    updated_a = _put(
        auth_client,
        first,
        {**ana, "If-Match": '"1"'},
        verdict="true_positive",
        note="Ana edited",
    )
    assert updated_a.status_code == 200
    assert updated_a.headers["ETag"] == '"2"'
    updated_b = _put(
        auth_client,
        first,
        {**bea, "If-Match": '"1"'},
        verdict="false_positive",
        note="Bea edited",
    )
    assert updated_b.status_code == 200
    assert updated_b.headers["ETag"] == '"2"'
    assert auth_client.get(f"/api/v1/candidates/{first}", headers=ana).json()[
        "annotation"
    ]["note"] == "Ana edited"

    # A is now stale (its own current version is 2, not 1), while B is fine.
    stale = _put(
        auth_client, first, {**ana, "If-Match": '"1"'}, note="stale tab"
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "REVIEW_STALE_WRITE"
    assert stale.json()["details"]["current"]["note"] == "Ana edited"


def test_clear_and_recreate_keep_one_monotonic_clock_per_pair(auth_client) -> None:
    _, _, people, candidates = _dataset_review(auth_client)
    headers = _headers(people, "annotator")
    candidate_id = candidates[0]
    saved = _put(auth_client, candidate_id, headers, note="v1")
    assert saved.json()["review_version"] == 1
    edited = _put(auth_client, candidate_id, {**headers, "If-Match": '"1"'}, note="v2")
    assert edited.status_code == 200 and edited.json()["review_version"] == 2
    cleared = auth_client.delete(
        f"/api/v1/candidates/{candidate_id}/annotation",
        headers={**headers, "If-Match": '"2"'},
    )
    assert cleared.status_code == 204
    after_clear = auth_client.get(
        f"/api/v1/candidates/{candidate_id}", headers=headers
    )
    assert after_clear.json()["annotation"] is None
    assert after_clear.json()["review_version"] == 3
    assert "ETag" not in after_clear.headers
    recreated = _put(
        auth_client,
        candidate_id,
        {**headers, "If-None-Match": "*"},
        note="v4",
    )
    assert recreated.status_code == 200, recreated.text
    assert recreated.json()["review_version"] == 4
    assert recreated.headers["ETag"] == '"4"'
    # A stale tab from before the clear cannot overwrite the recreated decision.
    stale = _put(
        auth_client, candidate_id, {**headers, "If-Match": '"2"'}, note="late old tab"
    )
    assert stale.status_code == 412
    assert stale.json()["details"]["current"]["note"] == "v4"
    with db.SessionLocal() as session:
        clock = session.scalar(
            select(AnnotationClock).where(
                AnnotationClock.candidate_id == candidate_id,
                AnnotationClock.reviewer_user_id == people["annotator"]["user_id"],
            )
        )
        assert clock is not None and clock.review_version == 4


def test_export_selects_latest_reviewed_at_and_reports_annotation_count(auth_client) -> None:
    admin, dataset, people, candidates = _dataset_review(auth_client)
    second = _second_annotator(auth_client, admin, dataset["id"])
    candidate_id = candidates[0]
    ana = _headers(people, "annotator")
    bea = auth_header(second["token"])
    _put(auth_client, candidate_id, ana, note="Ana first")
    _put(auth_client, candidate_id, bea, verdict="false_positive", note="Bea latest?")
    admin_token = admin["access_token"]

    # Force a deterministic tie: same reviewed_at, highest annotation id wins
    # (Bea's row is the second/highest id).  Also prove a later timestamp beats
    # a higher id regardless of insertion order.
    tie = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    with db.SessionLocal() as session:
        session.execute(
            update(Annotation)
            .where(Annotation.candidate_id == candidate_id)
            .values(updated_at=tie)
        )
        session.commit()
    # The preflight must use the same winner as the worker even when
    # another reviewer has an acceptance with the exact same timestamp.
    refused = auth_client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={}, headers=auth_header(admin_token)
    )
    assert refused.status_code == 409 and refused.json()["code"] == "NO_ACCEPTED_CANDIDATES"
    manifest, openlabel, rows, raw = _export_as_admin(auth_client, dataset["id"], admin_token)
    (item,) = manifest["items"]
    assert item["candidate_id"] == candidate_id
    assert item["annotation_count"] == 2
    assert item["verdict"] == "false_positive"
    assert item["note"] == "Bea latest?"
    assert item["reviewed_at"] == tie.isoformat()
    assert manifest["annotation_policy"].startswith("latest saved annotation")
    assert rows[0]["verdict"] == "false_positive"
    action = openlabel["openlabel"]["actions"][str(candidate_id)]
    statuses = {e["name"]: e["val"] for e in action["action_data"]["text"]}
    assert statuses["review_status"] == "false_positive"
    for blob in (json.dumps(manifest), json.dumps(openlabel), str(rows), raw):
        assert "Ana Annotator" not in blob
        assert "Bea Second Annotator" not in blob
        assert "reviewer_name" not in blob
        assert "reviewer_user_id" not in blob

    # An older row with a higher id must lose to a strictly later reviewed_at.
    with db.SessionLocal() as session:
        session.execute(
            update(Annotation)
            .where(
                Annotation.candidate_id == candidate_id,
                Annotation.reviewer_user_id == people["annotator"]["user_id"],
            )
            .values(updated_at=tie.replace(hour=13), note="Ana later")
        )
        session.commit()
    manifest2, openlabel2, rows2, _ = _export_as_admin(
        auth_client, dataset["id"], admin_token
    )
    (item2,) = manifest2["items"]
    assert item2["annotation_count"] == 2
    assert item2["verdict"] == "true_positive"
    assert item2["note"] == "Ana later"
    assert item2["reviewed_at"] == tie.replace(hour=13).isoformat()
    assert rows2[0]["note"] == "Ana later"
    action2 = openlabel2["openlabel"]["actions"][str(candidate_id)]
    statuses2 = {e["name"]: e["val"] for e in action2["action_data"]["text"]}
    assert statuses2["review_status"] == "true_positive"


def test_job_candidate_list_is_also_scoped_to_the_caller(auth_client) -> None:
    admin, dataset, people, candidates = _dataset_review(auth_client)
    second = _second_annotator(auth_client, admin, dataset["id"])
    candidate_id = candidates[0]
    _put(auth_client, candidate_id, _headers(people, "annotator"), note="Ana")
    with db.SessionLocal() as session:
        job_id = session.get(Candidate, candidate_id).job_id
    ana = auth_client.get(f"/api/v1/jobs/{job_id}/candidates", headers=_headers(people, "annotator"))
    assert ana.status_code == 200
    by_id = {row["id"]: row for row in ana.json()}
    assert by_id[candidate_id]["annotation"]["note"] == "Ana"
    bea = auth_client.get(
        f"/api/v1/jobs/{job_id}/candidates", headers=auth_header(second["token"])
    )
    assert bea.status_code == 200
    assert all(row["annotation"] is None for row in bea.json())
