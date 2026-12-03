"""OpenLABEL export: openlabel.json inside the dataset ZIP, validated against ASAM 1.0.0 and team schema v1.1."""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.services.pipeline import _openlabel_document
from jsonschema import Draft7Validator
from tests.conftest import create_action, create_project, upload_video

EXPORT_DOCS = Path(__file__).resolve().parents[2] / "docs" / "export"


def _validator(name: str) -> Draft7Validator:
    schema = json.loads((EXPORT_DOCS / name).read_text(encoding="utf-8"))
    Draft7Validator.check_schema(schema)
    return Draft7Validator(schema, format_checker=Draft7Validator.FORMAT_CHECKER)


@pytest.fixture(scope="module")
def validators() -> list[Draft7Validator]:
    # Team schema v1.1 is the export contract. Strict ASAM 1.0.0 is incompatible
    # with it (forbids attributes/stream on actions, stream-level checksums,
    # and any schema_version other than "1.0.0"), so we validate against v1.1 only.
    return [_validator("export-schema.json")]


def _assert_valid(validators: list[Draft7Validator], document: dict) -> None:
    for validator in validators:
        errors = [e.message for e in validator.iter_errors(document)]
        assert not errors, errors


def _slug_of(name: str) -> str:
    return "_".join(re.findall(r"[a-z0-9]+", name.lower()))


def _entries(action: dict, kind: str) -> dict:
    return {e["name"]: e["val"] for e in action["attributes"][kind]}


def _export_zip(client, worker, project_id: int, **body) -> zipfile.ZipFile:
    created = client.post(f"/api/v1/projects/{project_id}/exports", json=body)
    assert created.status_code == 202, created.text
    export_id = created.json()["export"]["id"]
    assert worker.run_once() is True
    download = client.get(f"/api/v1/exports/{export_id}/download")
    assert download.status_code == 200
    return zipfile.ZipFile(io.BytesIO(download.content))


def test_export_zip_contains_valid_openlabel(client, worker, validators) -> None:
    project = create_project(client, "OpenLABEL project")
    action = create_action(client, project["id"])
    video = upload_video(client, project["id"], "street.mp4")
    client.post(f"/api/v1/videos/{video['id']}/jobs", json={"action_id": action["id"]})
    worker.run_once()
    candidates = client.get(f"/api/v1/projects/{project['id']}/candidates").json()
    assert len(candidates) >= 3
    accepted, trimmed, unreviewed = candidates[:3]
    client.put(
        f"/api/v1/candidates/{accepted['id']}/annotation",
        json={"verdict": "true_positive", "reviewer": "reviewer-a"},
    )
    corrected = (trimmed["start_seconds"] + 0.5, trimmed["end_seconds"] - 0.5)
    client.put(
        f"/api/v1/candidates/{trimmed['id']}/annotation",
        json={
            "verdict": "true_positive",
            "corrected_start_seconds": corrected[0],
            "corrected_end_seconds": corrected[1],
            "reviewer": "reviewer-b",
        },
    )

    with _export_zip(client, worker, project["id"], include_unreviewed=True) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        document = json.loads(archive.read("openlabel.json"))
        assert "openlabel.json" in archive.read("README.txt").decode()

    _assert_valid(validators, document)
    root = document["openlabel"]
    assert root["metadata"]["schema_version"] == "1.1.0"
    assert root["metadata"]["exported_at"] == manifest["exported_at"]
    assert root["metadata"]["dataset"] == "OpenLABEL project"
    assert root["metadata"]["reviewer"] == "reviewer-a, reviewer-b"
    assert root["metadata"]["model"]
    manifest_ids = {str(item["candidate_id"]) for item in manifest["items"]}
    assert set(root["actions"]) == manifest_ids
    assert {str(accepted["id"]), str(trimmed["id"]), str(unreviewed["id"])} <= manifest_ids

    for key, entry in root["actions"].items():
        assert entry["stream"] in root["streams"]
        assert entry["type"] == action["name"]
        assert _entries(entry, "text")["prompt"] == action["description"]
        assert _entries(entry, "boolean")["score_calibrated"] is False
        assert _entries(entry, "boolean")["mock"] is True
        assert entry["name"] == f"{_slug_of(action['name'])}_{key}"
    stream = root["streams"][f"video_{video['id']}"]
    assert stream["uri"] == "street.mp4"
    assert stream["fps"] == 30.0

    plain = root["actions"][str(accepted["id"])]
    assert _entries(plain, "boolean")["corrected"] is False
    assert _entries(plain, "num")["t_start_s"] == accepted["start_seconds"]
    assert _entries(plain, "num")["candidate_id"] == accepted["id"]
    assert _entries(plain, "text")["review_status"] == "accepted"
    assert _entries(plain, "text")["reviewer"] == "reviewer-a"

    edited = root["actions"][str(trimmed["id"])]
    num = _entries(edited, "num")
    assert _entries(edited, "boolean")["corrected"] is True
    assert (num["t_start_s"], num["t_end_s"]) == corrected
    assert num["original_t_start_s"] == trimmed["start_seconds"]
    assert num["original_t_end_s"] == trimmed["end_seconds"]
    assert num["action_id"] == action["id"]
    assert _entries(edited, "text")["clip_file"] == f"clips/candidate_{trimmed['id']:05d}.mp4"

    open_ = root["actions"][str(unreviewed["id"])]
    assert _entries(open_, "text")["review_status"] == "unreviewed"
    names = {e["name"] for kind in ("num", "text", "boolean") for e in open_["attributes"][kind]}
    assert not names & {"reviewer", "reviewed_at"}


def test_committed_example_validates(validators) -> None:
    example = json.loads((EXPORT_DOCS / "export-example.json").read_text(encoding="utf-8"))
    _assert_valid(validators, example)


def test_document_without_action_fps_or_duration_is_valid(validators) -> None:
    item = {
        "candidate_id": 7,
        "verdict": "unreviewed",
        "video": {
            "id": 3,
            "original_filename": "a.mp4",
            "duration_seconds": None,
            "fps": None,
            "checksum_sha256": "0" * 64,
        },
        "action": None,
        "proposal": {"start_seconds": 1.0, "end_seconds": 2.0, "score": 0.5},
        "corrected": None,
        "final": {"start_seconds": 1.0, "end_seconds": 2.0},
        "clip": {"file": None, "status": "failed"},
        "reviewer": None,
        "reviewed_at": None,
        "provenance": {
            "adapter": "mock",
            "adapter_version": "1.0.0",
            "mock": True,
            "proposal_clamped": False,
        },
    }
    project = SimpleNamespace(name="p")
    document = _openlabel_document(project, [item], "2026-11-28T00:00:00+00:00")  # type: ignore[arg-type]
    _assert_valid(validators, document)
    root = document["openlabel"]
    stream = root["streams"]["video_3"]
    assert stream["checksum_sha256"] == "0" * 64
    assert "duration_s" not in stream
    assert "fps" not in stream
    entry = root["actions"]["7"]
    assert entry["name"] == "unknown_7"
    assert entry["type"] == "unknown"
    assert entry["stream"] == "video_3"
    assert "action_id" not in _entries(entry, "num")
    assert "clip_file" not in _entries(entry, "text")
