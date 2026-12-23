"""Phase 4: ActivityNet JSON / THUMOS CSV formats and negative-example polarity."""

from __future__ import annotations

import csv
import io
import json
import zipfile

from tests.test_dataset_export import PROMPT, _search_with_candidates


def _export(
    client,
    worker,
    dataset_id: int,
    *,
    format: str,
    include_unreviewed: bool = False,
    include_rejected: bool = False,
):
    created = client.post(
        f"/api/v1/datasets/{dataset_id}/exports",
        json={
            "include_unreviewed": include_unreviewed,
            "include_rejected": include_rejected,
            "format": format,
        },
    )
    assert created.status_code == 202, created.text
    assert created.json()["export"]["format"] == format
    if created.json()["export"]["status"] != "ready":
        assert worker.run_once() is True
    export_id = created.json()["export"]["id"]
    download = client.get(f"/api/v1/exports/{export_id}/download")
    assert download.status_code == 200, download.text
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    return export_id, archive, download.content


def _reviewed_dataset(client, worker):
    dataset, search, candidates = _search_with_candidates(client, worker)
    accepted, rejected = candidates[0], candidates[1]
    corrected = (accepted["start_seconds"] + 0.5, accepted["end_seconds"] - 0.5)
    saved = client.put(
        f"/api/v1/candidates/{accepted['id']}/annotation",
        json={
            "verdict": "true_positive",
            "corrected_start_seconds": corrected[0],
            "corrected_end_seconds": corrected[1],
            "reviewer": "Secret Reviewer PII",
            "note": "accepted note",
        },
    )
    assert saved.status_code == 200, saved.text
    saved = client.put(
        f"/api/v1/candidates/{rejected['id']}/annotation",
        json={
            "verdict": "false_positive",
            "reviewer": "Secret Reviewer PII",
            "note": "rejected hard negative",
        },
    )
    assert saved.status_code == 200, saved.text
    return dataset, search, accepted, rejected, corrected


def test_activitynet_json_is_canonical_negative_aware_and_pii_free(client, worker) -> None:
    dataset, _search, accepted, rejected, corrected = _reviewed_dataset(client, worker)
    export_id, archive, _content = _export(
        client, worker, dataset["id"], format="activitynet", include_rejected=True
    )
    names = set(archive.namelist())
    assert {"manifest.json", "labels.csv", "openlabel.json", "activitynet.json", "README.txt"} <= names
    assert "thumos.csv" not in names
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["export_format"] == "activitynet"
    assert "exported_at" in manifest and manifest["item_count"] == 2
    by_candidate = {item["candidate_id"]: item for item in manifest["items"]}
    assert by_candidate[accepted["id"]]["label_polarity"] == "positive"
    assert by_candidate[rejected["id"]]["label_polarity"] == "negative"
    assert by_candidate[accepted["id"]]["label_polarity"] != by_candidate[rejected["id"]]["label_polarity"]
    assert all("reviewer" not in item for item in manifest["items"])

    document = json.loads(archive.read("activitynet.json"))
    assert document["style"] == "activitynet-localization-1.3"
    assert document["scope"] == {"dataset": {"id": dataset["id"], "name": "Export DS"}}
    assert document["taxonomy"] == ["Waves"]
    assert len(document["database"]) == 1
    (video_entry,) = document["database"].values()
    assert video_entry["video_name"] == "clip.mp4"
    assert video_entry["duration"] is not None and video_entry["fps"] == 30.0
    annotations = {row["candidate_id"]: row for row in video_entry["annotations"]}
    assert set(annotations) == {accepted["id"], rejected["id"]}
    positive = annotations[accepted["id"]]
    negative = annotations[rejected["id"]]
    assert positive["label"] == "Waves" and positive["action_name"] == "Waves"
    assert positive["prompt"] == PROMPT
    assert positive["segment"] == list(corrected)
    assert positive["label_polarity"] == "positive"
    assert positive["annotation_count"] == 1
    assert positive["clip"] == f"clips/candidate_{accepted['id']:05d}.mp4"
    assert negative["label"] == "Waves" and negative["prompt"] == PROMPT
    assert negative["segment"] == [rejected["start_seconds"], rejected["end_seconds"]]
    assert negative["label_polarity"] == "negative"
    assert negative["clip"] == f"clips/candidate_{rejected['id']:05d}.mp4"
    assert negative["clip"] in names, "a rejected clip is kept as a negative example"
    assert all("reviewer" not in row for row in video_entry["annotations"])

    # The primary OpenLABEL bundle stays present and carries the same polarity.
    openlabel = json.loads(archive.read("openlabel.json"))["openlabel"]
    texts = {
        key: {entry["name"]: entry["val"] for entry in entry["action_data"]["text"]}
        for key, entry in openlabel["actions"].items()
    }
    assert texts[str(accepted["id"])]["label_polarity"] == "positive"
    assert texts[str(rejected["id"])]["label_polarity"] == "negative"
    rows = list(csv.DictReader(io.StringIO(archive.read("labels.csv").decode())))
    assert list(rows[0])[-3:] == ["prompt", "start_frame", "end_frame"]
    assert {row["candidate_id"]: row["label_polarity"] for row in rows} == {
        str(accepted["id"]): "positive",
        str(rejected["id"]): "negative",
    }
    raw = b"\n".join(archive.read(name) for name in names if not name.startswith("clips/"))
    assert b"Secret Reviewer PII" not in raw
    assert b"reviewer_user_id" not in raw
    assert b"reviewer_name" not in raw
    assert client.get(f"/api/v1/exports/{export_id}").json()["format"] == "activitynet"


def test_thumos_csv_is_canonical_negative_aware_and_pii_free(client, worker) -> None:
    dataset, _search, accepted, rejected, corrected = _reviewed_dataset(client, worker)
    export_id, archive, _content = _export(
        client, worker, dataset["id"], format="thumos", include_rejected=True
    )
    names = set(archive.namelist())
    assert {"manifest.json", "labels.csv", "openlabel.json", "thumos.csv", "README.txt"} <= names
    assert "activitynet.json" not in names
    assert json.loads(archive.read("manifest.json"))["export_format"] == "thumos"
    rows = list(csv.DictReader(io.StringIO(archive.read("thumos.csv").decode())))
    assert len(rows) == 2
    header = list(rows[0])
    assert header[:8] == [
        "video_id",
        "video_filename",
        "label",
        "action_name",
        "start",
        "end",
        "score",
        "label_polarity",
    ]
    assert not [column for column in header if "review" in column and column != "reviewed_at"]
    by_candidate = {int(row["candidate_id"]): row for row in rows}
    positive, negative = by_candidate[accepted["id"]], by_candidate[rejected["id"]]
    for row in (positive, negative):
        assert row["label"] == "Waves" and row["action_name"] == "Waves"
        assert row["prompt"] == PROMPT
        assert row["video_id"] == str(accepted["video_id"])
        assert row["video_filename"] == "clip.mp4"
    assert (float(positive["start"]), float(positive["end"])) == corrected
    assert (float(negative["start"]), float(negative["end"])) == (
        rejected["start_seconds"],
        rejected["end_seconds"],
    )
    assert positive["label_polarity"] == "positive"
    assert negative["label_polarity"] == "negative"
    assert negative["clip_file"] == f"clips/candidate_{rejected['id']:05d}.mp4"
    assert negative["clip_file"] in names, "rejected clip is exported as a negative example"
    raw = b"\n".join(archive.read(name) for name in names if not name.startswith("clips/"))
    assert b"Secret Reviewer PII" not in raw
    assert b"reviewer_user_id" not in raw
    assert b"reviewer_name" not in raw
    assert client.get(f"/api/v1/exports/{export_id}").json()["format"] == "thumos"

    # Unreviewed rows are explicit unlabelled snapshots, never negative examples.
    _id, all_archive, _content = _export(
        client, worker, dataset["id"], format="thumos", include_unreviewed=True, include_rejected=True
    )
    all_rows = list(csv.DictReader(io.StringIO(all_archive.read("thumos.csv").decode())))
    assert len(all_rows) > 2
    polarities = {row["label_polarity"] for row in all_rows}
    assert polarities == {"positive", "negative", "unreviewed"}


def test_default_openlabel_bundle_and_format_scoped_pending_dedupe(client, worker) -> None:
    dataset, _search, _accepted, _rejected, _corrected = _reviewed_dataset(client, worker)
    export_id, archive, _ = _export(client, worker, dataset["id"], format="openlabel")
    names = set(archive.namelist())
    assert {"manifest.json", "labels.csv", "openlabel.json", "README.txt"} <= names
    assert "activitynet.json" not in names and "thumos.csv" not in names
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["export_format"] == "openlabel"
    assert all(item["label_polarity"] in {"positive", "negative"} for item in manifest["items"])

    # Another pending export with the same options/format joins; a different format is distinct.
    first = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports",
        json={"include_unreviewed": True, "format": "activitynet"},
    )
    assert first.status_code == 202 and first.json()["export"]["id"] != export_id
    again = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports",
        json={"include_unreviewed": True, "format": "activitynet.json"},
    )
    assert again.status_code == 202
    assert again.json()["export"]["id"] == first.json()["export"]["id"]
    assert again.json()["export"]["format"] == "activitynet"
    other = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports",
        json={"include_unreviewed": True, "format": "thumos"},
    )
    assert other.status_code == 202 and other.json()["export"]["id"] != first.json()["export"]["id"]
    # Unknown format remains a validation error.
    bad = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"format": "csv"}
    )
    assert bad.status_code == 422
