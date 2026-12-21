"""Dataset-scoped export: one archive per dataset, carrying each candidate's search prompt."""

from __future__ import annotations

import csv
import io
import json
import zipfile

from app import db
from app.models import DatasetExport, ProcessingJob, Video
from app.services.media import MediaError, VideoMetadata
from app.services.storage import StorageError
from app.worker import JobWorker
from sqlalchemy import select
from tests.conftest import (
    FakeExtractor,
    FakeProbe,
    accept_invitation,
    auth_header,
    bootstrap_admin,
    create_action,
    create_dataset,
    create_project,
    invite_user,
    make_video_bytes,
    upload_video,
)

PROMPT = "a person waves at the camera"


def _search_with_candidates(client, worker) -> tuple[dict, dict, list[dict]]:
    dataset = client.post("/api/v1/datasets", json={"name": "Export DS", "description": ""}).json()
    client.post(
        f"/api/v1/datasets/{dataset['id']}/videos",
        files={"file": ("clip.mp4", make_video_bytes(), "video/mp4")},
    )
    search = client.post(
        f"/api/v1/datasets/{dataset['id']}/searches", json={"prompt": PROMPT, "title": "Waves"}
    ).json()
    assert worker.run_once() is True
    candidates = client.get(f"/api/v1/searches/{search['id']}/candidates").json()
    assert len(candidates) >= 2
    return dataset, search, candidates


def test_dataset_export_carries_search_prompt_and_corrected_bounds(client, worker) -> None:
    dataset, search, candidates = _search_with_candidates(client, worker)
    first = candidates[0]
    corrected = (first["start_seconds"] + 0.5, first["end_seconds"] - 0.5)
    assert (
        client.put(
            f"/api/v1/candidates/{first['id']}/annotation",
            json={
                "verdict": "true_positive",
                "corrected_start_seconds": corrected[0],
                "corrected_end_seconds": corrected[1],
            },
        ).status_code
        == 200
    )

    # Nothing reviewed beyond `first`; the other candidates need include_unreviewed.
    created = client.post(f"/api/v1/datasets/{dataset['id']}/exports", json={})
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["export"]["dataset_id"] == dataset["id"]
    assert body["export"]["project_id"] is None
    assert worker.run_once() is True
    export_id = body["export"]["id"]

    listed = client.get(f"/api/v1/datasets/{dataset['id']}/exports").json()
    assert [e["id"] for e in listed] == [export_id]
    assert listed[0]["status"] == "ready" and listed[0]["item_count"] == 1

    download = client.get(f"/api/v1/exports/{export_id}/download")
    assert download.status_code == 200
    assert f"dataset-{dataset['id']}" in download.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        rows = list(csv.DictReader(io.StringIO(archive.read("labels.csv").decode())))
        root = json.loads(archive.read("openlabel.json"))["openlabel"]
        readme = archive.read("README.txt").decode()

    assert "project" not in manifest
    assert manifest["dataset"] == {"id": dataset["id"], "name": "Export DS"}
    (item,) = manifest["items"]
    assert item["candidate_id"] == first["id"] and item["action"] is None
    assert item["search"] == {"id": search["id"], "title": "Waves", "prompt": PROMPT}
    assert (item["final"]["start_seconds"], item["final"]["end_seconds"]) == corrected
    assert "reviewer" not in item and "reviewed_at" in item

    (row,) = rows
    assert list(row)[-3:] == ["prompt", "start_frame", "end_frame"] and row["prompt"] == PROMPT
    assert row["action_name"] == "Waves"
    assert (float(row["start_seconds"]), float(row["end_seconds"])) == corrected
    assert "reviewer" not in row and "reviewed_at" in row

    assert root["metadata"]["project"] == "Export DS"
    action = root["actions"][str(first["id"])]
    assert action["type"] == "Waves"
    text = {e["name"]: e["val"] for e in action["action_data"]["text"]}
    assert text["prompt"] == PROMPT
    assert "reviewer" not in text and "reviewed_at" in text
    assert "dataset #" in readme

    # include_unreviewed pulls in the rest of the dataset's candidates.
    full = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_unreviewed": True}
    )
    assert worker.run_once() is True
    assert client.get(f"/api/v1/exports/{full.json()['export']['id']}").json()["item_count"] == len(
        candidates
    )

    assert client.delete(f"/api/v1/exports/{export_id}").status_code == 204
    assert client.get(f"/api/v1/exports/{export_id}").status_code == 404


def test_dataset_export_empty_and_unreviewed_errors(client, worker) -> None:
    dataset = client.post("/api/v1/datasets", json={"name": "Empty", "description": ""}).json()
    empty = client.post(f"/api/v1/datasets/{dataset['id']}/exports", json={})
    assert empty.status_code == 409 and empty.json()["code"] == "EMPTY_DATASET"
    assert client.post("/api/v1/datasets/9999/exports", json={}).status_code == 404

    dataset, _, _ = _search_with_candidates(client, worker)
    unreviewed = client.post(f"/api/v1/datasets/{dataset['id']}/exports", json={})
    assert unreviewed.status_code == 409
    assert unreviewed.json()["code"] == "NO_REVIEWED_CANDIDATES"


def test_project_export_unchanged_and_isolated_from_dataset_listing(client, worker) -> None:
    project = create_project(client, "Legacy")
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"], "legacy.mp4")
    client.post(f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]})
    worker.run_once()
    created = client.post(
        f"/api/v1/projects/{project['id']}/exports", json={"include_unreviewed": True}
    )
    assert created.status_code == 202
    assert created.json()["export"]["dataset_id"] is None
    assert worker.run_once() is True
    download = client.get(f"/api/v1/exports/{created.json()['export']['id']}/download")
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        header = archive.read("labels.csv").decode().splitlines()[0].split(",")
    assert manifest["project"]["name"] == "Legacy" and "dataset" not in manifest
    assert manifest["items"][0]["search"] is None
    assert header[:5] == ["candidate_id", "verdict", "video_id", "video_filename", "action_name"]

    dataset = client.post("/api/v1/datasets", json={"name": "Other", "description": ""}).json()
    assert client.get(f"/api/v1/datasets/{dataset['id']}/exports").json() == []


def test_dataset_export_access_control(auth_client) -> None:
    client = auth_client
    admin_token = bootstrap_admin(client)["access_token"]
    dataset = create_dataset(client, admin_token, "Private")

    def join(email: str, role: str, member: bool) -> dict:
        user = accept_invitation(client, invite_user(client, admin_token, email, role)["token"])
        if member:
            added = client.post(
                f"/api/v1/datasets/{dataset['id']}/members",
                json={"user_id": user["user"]["id"]},
                headers=auth_header(admin_token),
            )
            assert added.status_code == 201
        return auth_header(user["access_token"])

    annotator = join("ann@example.com", "annotator", member=True)
    dadmin = join("da@example.com", "dataset_admin", member=True)
    outsider = join("out@example.com", "dataset_admin", member=False)

    # Seed one export row directly: a queued export is enough for the access checks.
    with db.SessionLocal() as session:
        export = DatasetExport(dataset_id=dataset["id"], include_unreviewed=True)
        session.add(export)
        session.commit()
        export_id = export.id
    url = f"/api/v1/datasets/{dataset['id']}/exports"
    paths = [
        ("get", f"/api/v1/exports/{export_id}"),
        ("get", f"/api/v1/exports/{export_id}/download"),
        ("delete", f"/api/v1/exports/{export_id}"),
        ("get", url),
        ("post", url),
    ]

    def call(method: str, path: str, headers: dict | None = None):
        kwargs = {"json": {}} if method == "post" else {}
        return getattr(client, method)(path, headers=headers, **kwargs)

    for method, path in paths:  # anonymous
        assert call(method, path).status_code == 401, (method, path)
    for method, path in paths:  # annotator member
        response = call(method, path, annotator)
        assert response.status_code == 403, (method, path)
        assert response.json()["code"] == "FORBIDDEN"
    for method, path in paths:  # dataset_admin who is not a member
        assert call(method, path, outsider).status_code == 404, (method, path)

    # A member dataset_admin can use it all, including polling the export job.
    created = client.post(url, json={"include_unreviewed": True}, headers=dadmin)
    assert created.status_code == 409 and created.json()["code"] == "EMPTY_DATASET"
    assert client.get(url, headers=dadmin).json()[0]["id"] == export_id
    assert client.get(f"/api/v1/exports/{export_id}", headers=dadmin).status_code == 200
    assert client.get(f"/api/v1/exports/{export_id}/download", headers=dadmin).status_code == 409

    with db.SessionLocal() as session:
        job = ProcessingJob(kind="dataset_export", export_id=export_id)
        session.add(job)
        session.commit()
        job_id = job.id
    assert client.get(f"/api/v1/jobs/{job_id}", headers=dadmin).status_code == 200
    assert client.get(f"/api/v1/jobs/{job_id}", headers=outsider).status_code == 404
    # Annotators cannot use the export, so they do not see its job either.
    assert client.get(f"/api/v1/jobs/{job_id}", headers=annotator).status_code == 403
    listed_jobs = client.get("/api/v1/jobs", headers=annotator).json()
    assert job_id not in [j["id"] for j in listed_jobs]
    assert job_id in [j["id"] for j in client.get("/api/v1/jobs", headers=dadmin).json()]

    assert client.delete(f"/api/v1/exports/{export_id}", headers=dadmin).status_code == 204
    with db.SessionLocal() as session:
        assert session.scalar(select(DatasetExport).where(DatasetExport.id == export_id)) is None


def test_repeated_create_joins_the_pending_export(client, worker) -> None:
    dataset, _, _ = _search_with_candidates(client, worker)
    url = f"/api/v1/datasets/{dataset['id']}/exports"
    first = client.post(url, json={"include_unreviewed": True}).json()
    again = client.post(url, json={"include_unreviewed": True}).json()
    assert again["export"]["id"] == first["export"]["id"]
    assert again["job"]["id"] == first["job"]["id"]
    # A different snapshot kind is a different export.
    other = client.post(url, json={"include_unreviewed": False})
    assert other.status_code == 409  # nothing reviewed yet
    assert worker.run_once() is True
    after = client.post(url, json={"include_unreviewed": True}).json()
    assert after["export"]["id"] != first["export"]["id"]


def _export_reviewed_search(
    client, worker, *, prompt: str, title: str | None
) -> tuple[dict, dict, str, str, str]:
    """Create one reviewed candidate and return manifest/row/openlabel/readme text."""
    dataset = client.post(
        "/api/v1/datasets", json={"name": "Canonical labels", "description": ""}
    ).json()
    client.post(
        f"/api/v1/datasets/{dataset['id']}/videos",
        files={"file": ("clip.mp4", make_video_bytes(), "video/mp4")},
    )
    payload: dict[str, object] = {"prompt": prompt}
    if title is not None:
        payload["title"] = title
    search = client.post(f"/api/v1/datasets/{dataset['id']}/searches", json=payload).json()
    assert worker.run_once() is True
    candidate = client.get(f"/api/v1/searches/{search['id']}/candidates").json()[0]
    saved = client.put(
        f"/api/v1/candidates/{candidate['id']}/annotation",
        json={
            "verdict": "true_positive",
            "note": "reviewed in dev mode",
            "reviewer": "Secret Reviewer PII",
        },
    )
    assert saved.status_code == 200, saved.text
    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={}
    )
    assert created.status_code == 202, created.text
    assert worker.run_once() is True
    export_id = created.json()["export"]["id"]
    download = client.get(f"/api/v1/exports/{export_id}/download")
    assert download.status_code == 200, download.text
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        manifest_text = archive.read("manifest.json").decode()
        rows_text = archive.read("labels.csv").decode()
        openlabel_text = archive.read("openlabel.json").decode()
        readme = archive.read("README.txt").decode()
    return json.loads(manifest_text), json.loads(openlabel_text), rows_text, readme, openlabel_text


def test_export_has_one_canonical_action_label_and_no_reviewer_pii(client, worker) -> None:
    """Short name and refined prompt coexist without producing two labels.

    Every export file must use the same human-facing label ("Waves") and keep
    the prompt only in its prompt field.  The reviewer's name must never leak.
    """
    prompt = "a person waves at the camera"
    manifest, openlabel, rows_text, readme, openlabel_text = _export_reviewed_search(
        client, worker, prompt=prompt, title="Waves"
    )
    (item,) = manifest["items"]
    assert item["action"] is None
    assert item["search"] == {
        "id": item["search"]["id"],
        "title": "Waves",
        "prompt": prompt,
    }
    assert item["action_name"] == "Waves"
    assert item["action_name_source"] == "short_name"
    assert item["action_name"] != prompt
    assert prompt not in item["action_name"]

    rows = list(csv.DictReader(io.StringIO(rows_text)))
    assert [(row["action_name"], row["prompt"]) for row in rows] == [("Waves", prompt)]

    action = openlabel["openlabel"]["actions"][str(item["candidate_id"])]
    assert action["type"] == "Waves"
    assert action["name"] == f"waves_{item['candidate_id']}"
    text = {entry["name"]: entry["val"] for entry in action["action_data"]["text"]}
    assert text["prompt"] == prompt
    assert "reviewed_at" in text
    assert "reviewer" not in text and "reviewer_name" not in text

    for blob in (json.dumps(manifest), rows_text, openlabel_text, readme):
        assert "Secret Reviewer PII" not in blob
        assert "reviewer_name" not in blob
    assert "not real AI detection" in readme


def test_export_collapses_an_identical_title_and_prompt_to_one_label(client, worker) -> None:
    """An auto-title/copied refined prompt must not appear as a second label."""
    prompt = "A person opens a door."
    manifest, openlabel, rows_text, _readme, _ = _export_reviewed_search(
        client, worker, prompt=prompt, title=prompt
    )
    (item,) = manifest["items"]
    assert item["action_name"] == prompt
    assert item["action_name_source"] == "prompt"
    assert item["search"]["title"] == prompt and item["search"]["prompt"] == prompt

    rows = list(csv.DictReader(io.StringIO(rows_text)))
    assert rows[0]["action_name"] == prompt
    assert rows[0]["prompt"] == prompt
    action = openlabel["openlabel"]["actions"][str(item["candidate_id"])]
    assert action["type"] == prompt
    # The action key is a slug plus the candidate id, never a concatenation of
    # the short name and the prompt.
    assert action["name"] == f"a_person_opens_a_door_{item['candidate_id']}"


def _export_archive(client, worker, dataset_id: int, **body) -> zipfile.ZipFile:
    created = client.post(f"/api/v1/datasets/{dataset_id}/exports", json=body)
    assert created.status_code == 202, created.text
    assert worker.run_once() is True
    return _download_export(client, created.json()["export"]["id"])


def _download_export(client, export_id: int) -> zipfile.ZipFile:
    download = client.get(f"/api/v1/exports/{export_id}/download")
    assert download.status_code == 200
    return zipfile.ZipFile(io.BytesIO(download.content))


def test_export_cuts_clips_at_final_interval(client, worker, extractor) -> None:
    dataset, _, candidates = _search_with_candidates(client, worker)
    first, second = candidates[0], candidates[1]
    corrected = (first["start_seconds"] + 0.5, first["end_seconds"] - 0.5)
    client.put(
        f"/api/v1/candidates/{first['id']}/annotation",
        json={
            "verdict": "true_positive",
            "corrected_start_seconds": corrected[0],
            "corrected_end_seconds": corrected[1],
        },
    )
    extractor.calls.clear()

    with _export_archive(client, worker, dataset["id"], include_unreviewed=True) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        names = set(archive.namelist())
        csv_rows = list(csv.DictReader(io.StringIO(archive.read("labels.csv").decode())))
        readme = archive.read("README.txt").decode()
    assert manifest["schema_version"] == "1.2"
    assert "schema_version=1.2" in readme
    by_id = {item["candidate_id"]: item for item in manifest["items"]}
    assert len(by_id) == len(candidates)

    # Corrected item: cut at the corrected bounds, not the padded/capped preview.
    edited = by_id[first["id"]]
    assert edited["clip"] == {
        "file": f"clips/candidate_{first['id']:05d}.mp4",
        "status": "ready",
        "start_seconds": corrected[0],
        "end_seconds": corrected[1],
    }
    assert edited["clip"]["file"] in names
    assert corrected in extractor.calls
    # Unreviewed item: cut at the proposal bounds.
    plain = by_id[second["id"]]["clip"]
    assert (plain["start_seconds"], plain["end_seconds"]) == (
        second["start_seconds"],
        second["end_seconds"],
    )
    assert plain["status"] == "ready" and plain["file"] in names
    # One cut per item, each exactly at that item's final interval.
    assert sorted(extractor.calls) == sorted(
        (i["final"]["start_seconds"], i["final"]["end_seconds"]) for i in manifest["items"]
    )
    assert all(
        (i["clip"]["start_seconds"], i["clip"]["end_seconds"])
        == (i["final"]["start_seconds"], i["final"]["end_seconds"])
        for i in manifest["items"]
    )
    assert {r["clip_file"] for r in csv_rows} == {i["clip"]["file"] for i in by_id.values()}
    # The review-time preview clips are no longer copied into the archive.
    assert {n for n in names if n.startswith("clips/")} == {
        i["clip"]["file"] for i in by_id.values()
    }


def test_export_does_not_cap_a_long_final_interval(client, worker, extractor, settings) -> None:
    dataset, _, candidates = _search_with_candidates(client, worker)
    first = candidates[0]
    long_interval = (10.0, 10.0 + settings.clip_max_duration_seconds * 3)  # 270 s > the 90 s cap
    assert (
        client.put(
            f"/api/v1/candidates/{first['id']}/annotation",
            json={
                "verdict": "true_positive",
                "corrected_start_seconds": long_interval[0],
                "corrected_end_seconds": long_interval[1],
            },
        ).status_code
        == 200
    )
    extractor.calls.clear()

    with _export_archive(client, worker, dataset["id"]) as archive:
        (item,) = json.loads(archive.read("manifest.json"))["items"]
    assert extractor.calls == [long_interval]
    assert item["clip"]["status"] == "ready"
    assert item["clip"]["end_seconds"] - item["clip"]["start_seconds"] == 270.0


def test_export_survives_one_failed_clip(client, worker, extractor) -> None:
    dataset, _, candidates = _search_with_candidates(client, worker)
    bad = candidates[0]
    extractor.fail_on = {(bad["start_seconds"], bad["end_seconds"])}

    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_unreviewed": True}
    )
    assert worker.run_once() is True
    export = client.get(f"/api/v1/exports/{created.json()['export']['id']}").json()
    assert export["status"] == "ready"  # one bad cut never fails the export
    with _export_archive(client, worker, dataset["id"], include_unreviewed=True) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        names = set(archive.namelist())
        csv_rows = {
            int(r["candidate_id"]): r
            for r in csv.DictReader(io.StringIO(archive.read("labels.csv").decode()))
        }
        root = json.loads(archive.read("openlabel.json"))["openlabel"]
    by_id = {item["candidate_id"]: item["clip"] for item in manifest["items"]}
    assert by_id[bad["id"]] == {
        "file": None,
        "status": "failed",
        "start_seconds": bad["start_seconds"],
        "end_seconds": bad["end_seconds"],
    }
    assert f"clips/candidate_{bad['id']:05d}.mp4" not in names
    assert csv_rows[bad["id"]]["clip_file"] == ""
    text = {e["name"] for e in root["actions"][str(bad["id"])]["action_data"]["text"]}
    assert "clip_file" not in text
    for candidate in candidates[1:]:
        assert by_id[candidate["id"]]["status"] == "ready"
        assert by_id[candidate["id"]]["file"] in names


def test_export_leaves_no_temp_files_and_reports_missing_source(
    client, worker, extractor, settings
) -> None:
    dataset, _, candidates = _search_with_candidates(client, worker)
    extractor.fail = True  # every cut fails, after the extractor may have touched the temp dir
    with _export_archive(client, worker, dataset["id"], include_unreviewed=True) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert not [n for n in archive.namelist() if n.startswith("clips/")]
    assert {i["clip"]["status"] for i in manifest["items"]} == {"failed"}
    assert manifest["item_count"] == len(candidates)
    assert not list(settings.storage_root.glob("tmp*"))  # TemporaryDirectory removed with its cuts

    # The source file vanished from storage: the cut fails cleanly, the export still succeeds.
    extractor.fail = False
    extractor.calls.clear()
    with db.SessionLocal() as session:
        for video in session.scalars(select(Video)):
            (settings.storage_root / video.storage_key).unlink()
    with _export_archive(client, worker, dataset["id"], include_unreviewed=True) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert extractor.calls == []
    assert {i["clip"]["status"] for i in manifest["items"]} == {"failed"}


class _AudioOnlyProbe(FakeProbe):
    """Valid for the source video, but reports no video stream for one cut clip."""

    def __init__(self, reject_name: str) -> None:
        super().__init__()
        self.reject_name = reject_name

    def probe(self, path):
        if path.name == self.reject_name:
            return VideoMetadata(
                duration_seconds=0.0,
                width=None,
                height=None,
                fps=None,
                codec=None,
            )
        return super().probe(path)


class _EmptyClipExtractor(FakeExtractor):
    """Writes zero bytes for every cut, like a failed ffmpeg run."""

    def extract(self, source, destination, start, end) -> None:
        self.calls.append((start, end))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"")


class _EmptyClipProbe(FakeProbe):
    """Rejects an empty cut the way FFmpegMediaProbe rejects an unreadable file."""

    def probe(self, path):
        if path.name.startswith("cut_") and path.stat().st_size == 0:
            raise MediaError("MEDIA_PROBE_FAILED", "video duration is missing or zero")
        return super().probe(path)


def test_export_rejects_clip_without_a_video_stream(client, worker, app, settings, extractor) -> None:
    dataset, _, candidates = _search_with_candidates(client, worker)
    bad = candidates[0]
    probe = _AudioOnlyProbe(f"cut_{bad['id']}.mp4")
    export_worker = JobWorker(settings, storage=app.state.storage, probe=probe, extractor=extractor)

    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_unreviewed": True}
    )
    assert created.status_code == 202, created.text
    assert export_worker.run_once() is True
    export_id = created.json()["export"]["id"]
    export = client.get(f"/api/v1/exports/{export_id}").json()
    assert export["status"] == "ready"

    with _download_export(client, export_id) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        names = set(archive.namelist())
        csv_rows = {
            int(r["candidate_id"]): r
            for r in csv.DictReader(io.StringIO(archive.read("labels.csv").decode()))
        }
    by_id = {item["candidate_id"]: item["clip"] for item in manifest["items"]}
    assert by_id[bad["id"]] == {
        "file": None,
        "status": "failed",
        "start_seconds": bad["start_seconds"],
        "end_seconds": bad["end_seconds"],
    }
    assert f"clips/candidate_{bad['id']:05d}.mp4" not in names
    assert csv_rows[bad["id"]]["clip_file"] == ""
    for candidate in candidates[1:]:
        assert by_id[candidate["id"]]["status"] == "ready"
        assert by_id[candidate["id"]]["file"] in names
    assert not list(settings.storage_root.glob("tmp*"))


def test_export_rejects_empty_extracted_clip(client, worker, app, settings) -> None:
    dataset, _, candidates = _search_with_candidates(client, worker)
    export_worker = JobWorker(
        settings,
        storage=app.state.storage,
        probe=_EmptyClipProbe(),
        extractor=_EmptyClipExtractor(),
    )

    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_unreviewed": True}
    )
    assert created.status_code == 202, created.text
    assert export_worker.run_once() is True
    export_id = created.json()["export"]["id"]
    export = client.get(f"/api/v1/exports/{export_id}").json()
    assert export["status"] == "ready"

    with _download_export(client, export_id) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert not [n for n in archive.namelist() if n.startswith("clips/")]
    assert {i["clip"]["status"] for i in manifest["items"]} == {"failed"}
    assert manifest["item_count"] == len(candidates)
    assert not list(settings.storage_root.glob("tmp*"))


def test_export_over_size_limit_fails_without_attribute_error(
    client, worker, app, settings, probe, extractor
) -> None:
    dataset, _, _ = _search_with_candidates(client, worker)
    tiny = settings.model_copy(update={"max_export_bytes": 10})
    tiny_worker = JobWorker(
        tiny, storage=app.state.storage, probe=probe, extractor=extractor
    )
    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_unreviewed": True}
    )
    assert created.status_code == 202, created.text
    export_id = created.json()["export"]["id"]
    job_id = created.json()["job"]["id"]
    assert tiny_worker.run_once() is True

    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert job["attempts"] == 1  # deterministic size failure: never requeued
    assert job["error_code"] == "EXPORT_TOO_LARGE"
    assert "10 bytes" in job["error_message"]
    assert "VLM_MAX_EXPORT_BYTES" in job["error_message"]

    export = client.get(f"/api/v1/exports/{export_id}").json()
    assert export["status"] == "failed"
    assert export["error_message"] == job["error_message"]


def test_export_storage_error_fails_cleanly_without_retry(
    client, worker, app, monkeypatch
) -> None:
    dataset, _, _ = _search_with_candidates(client, worker)

    def _boom(*args, **kwargs):
        raise StorageError("storage key is not a usable path")

    monkeypatch.setattr(app.state.storage, "save_stream", _boom)
    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_unreviewed": True}
    )
    assert created.status_code == 202, created.text
    export_id = created.json()["export"]["id"]
    job_id = created.json()["job"]["id"]
    assert worker.run_once() is True

    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert job["attempts"] == 1
    assert job["error_code"] == "STORAGE_ERROR"
    assert job["error_message"] == "storage key is not a usable path"

    export = client.get(f"/api/v1/exports/{export_id}").json()
    assert export["status"] == "failed"
    assert export["error_message"] == job["error_message"]
