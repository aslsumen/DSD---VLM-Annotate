"""EXP-2: rejected candidates are exported as negatives only when asked for."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from tests.test_dataset_export import _search_with_candidates
from tests.test_export_formats import _export, _reviewed_dataset


def _manifest(archive) -> dict:
    return json.loads(archive.read("manifest.json"))


def test_rejected_candidates_are_left_out_by_default(client, worker) -> None:
    dataset, _search, accepted, _rejected, _corrected = _reviewed_dataset(client, worker)
    export_id, archive, _content = _export(client, worker, dataset["id"], format="zip")

    manifest = _manifest(archive)
    assert manifest["include_rejected"] is False
    assert [item["candidate_id"] for item in manifest["items"]] == [accepted["id"]]
    assert {item["label_polarity"] for item in manifest["items"]} == {"positive"}
    labels = list(csv.DictReader(io.StringIO(archive.read("labels.csv").decode())))
    assert [row["label_polarity"] for row in labels] == ["positive"]
    actions = json.loads(archive.read("openlabel.json"))["openlabel"]["actions"]
    assert set(actions) == {str(accepted["id"])}
    assert len([name for name in archive.namelist() if name.startswith("clips/")]) == 1
    assert "Rejected candidates are LEFT OUT" in archive.read("README.txt").decode()
    assert client.get(f"/api/v1/exports/{export_id}").json()["include_rejected"] is False


def test_rejected_candidates_are_negatives_with_clips_when_asked_for(client, worker) -> None:
    dataset, _search, accepted, rejected, _corrected = _reviewed_dataset(client, worker)
    export_id, archive, _content = _export(
        client, worker, dataset["id"], format="zip", include_rejected=True
    )

    manifest = _manifest(archive)
    assert manifest["include_rejected"] is True
    by_candidate = {item["candidate_id"]: item for item in manifest["items"]}
    assert by_candidate[accepted["id"]]["label_polarity"] == "positive"
    assert by_candidate[rejected["id"]]["label_polarity"] == "negative"
    assert by_candidate[rejected["id"]]["clip"]["file"] in archive.namelist()
    assert "Rejected candidates are INCLUDED" in archive.read("README.txt").decode()
    assert client.get(f"/api/v1/exports/{export_id}").json()["include_rejected"] is True


def test_an_export_with_only_rejected_candidates_needs_the_option(client, worker) -> None:
    dataset, _search, candidates = _search_with_candidates(client, worker)
    saved = client.put(
        f"/api/v1/candidates/{candidates[0]['id']}/annotation", json={"verdict": "false_positive"}
    )
    assert saved.status_code == 200, saved.text
    url = f"/api/v1/datasets/{dataset['id']}/exports"

    refused = client.post(url, json={})
    assert refused.status_code == 409
    assert refused.json()["code"] == "NO_ACCEPTED_CANDIDATES"

    _id, archive, _content = _export(client, worker, dataset["id"], format="zip", include_rejected=True)
    assert [item["label_polarity"] for item in _manifest(archive)["items"]] == ["negative"]
    # Unreviewed candidates alone are a valid (unlabelled) snapshot too.
    assert client.post(url, json={"include_unreviewed": True}).status_code == 202


def test_the_latest_decision_decides_whether_a_candidate_counts_as_accepted(client, worker) -> None:
    dataset, _search, candidates = _search_with_candidates(client, worker)
    url = f"/api/v1/candidates/{candidates[0]['id']}/annotation"
    assert client.put(url, json={"verdict": "true_positive"}).status_code == 200
    changed = client.put(url, json={"verdict": "false_positive"})
    assert changed.status_code == 200, changed.text
    refused = client.post(f"/api/v1/datasets/{dataset['id']}/exports", json={})
    assert refused.json()["code"] == "NO_ACCEPTED_CANDIDATES"


def test_a_second_click_joins_only_an_export_with_the_same_options(client, worker) -> None:
    dataset, _search, _accepted, _rejected, _corrected = _reviewed_dataset(client, worker)
    url = f"/api/v1/datasets/{dataset['id']}/exports"
    first = client.post(url, json={}).json()["export"]
    assert first["status"] == "queued"
    with_rejected = client.post(url, json={"include_rejected": True}).json()["export"]
    again = client.post(url, json={"include_rejected": False}).json()["export"]
    assert with_rejected["id"] != first["id"]
    assert again["id"] == first["id"]


def test_upgrade_marks_existing_exports_as_including_rejected(tmp_path, monkeypatch, settings) -> None:
    config = Config(output_buffer=StringIO())
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    database = tmp_path / "before.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database}")
    command.upgrade(config, "b7f3e1a9c5d2")
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO datasets (id, name, description, created_at, updated_at) "
            "VALUES (1, 'Old', '', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO dataset_exports (id, dataset_id, format, status, include_unreviewed, "
            "item_count, created_at) VALUES (1, 1, 'zip', 'ready', 0, 3, '2026-01-01')"
        )
    command.upgrade(config, "f4c7a2e9d1b6")
    with sqlite3.connect(database) as conn:
        # Built before the option existed: it did contain the rejected candidates.
        assert conn.execute("SELECT include_rejected FROM dataset_exports").fetchone() == (1,)
        conn.execute(
            "INSERT INTO dataset_exports (id, dataset_id, format, status, include_unreviewed, "
            "item_count, created_at) VALUES (2, 1, 'zip', 'queued', 0, 0, '2026-01-02')"
        )
        assert conn.execute("SELECT include_rejected FROM dataset_exports WHERE id = 2").fetchone() == (0,)
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'dataset_exports'").fetchone()[0]
        assert "AUTOINCREMENT" in sql  # added in place, not rebuilt
    command.downgrade(config, "b7f3e1a9c5d2")
    with sqlite3.connect(database) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(dataset_exports)")}
    assert "include_rejected" not in columns


@pytest.mark.parametrize("include_rejected", [False, True])
def test_export_requests_record_the_option(client, worker, include_rejected) -> None:
    dataset, _search, _accepted, _rejected, _corrected = _reviewed_dataset(client, worker)
    created = client.post(
        f"/api/v1/datasets/{dataset['id']}/exports", json={"include_rejected": include_rejected}
    )
    assert created.status_code == 202, created.text
    assert created.json()["export"]["include_rejected"] is include_rejected
    listed = client.get(f"/api/v1/datasets/{dataset['id']}/exports").json()
    assert listed[0]["include_rejected"] is include_rejected
