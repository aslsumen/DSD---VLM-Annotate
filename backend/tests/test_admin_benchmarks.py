from __future__ import annotations

import json
from pathlib import Path

from app.services.benchmarks import (
    BenchmarkSnapshotError,
    get_benchmarks_summary,
    load_snapshot,
)
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    invite_user,
)


def test_committed_snapshot_is_portable_real_and_pii_free() -> None:
    path = Path(__file__).resolve().parents[2] / "docs" / "benchmarks" / "latest_benchmarks_summary.json"
    raw = path.read_text(encoding="utf-8")
    assert path.stat().st_size < 50_000
    data = load_snapshot(path)
    assert data["schema"] == "vlm-admin-benchmarks-v1"
    assert len(data["kpi_runs"]) == 13
    assert {run["model"] for run in data["kpi_runs"]} == {"VideoJev-4B", "Gemini 3.5-flash-lite"}
    assert data["model_selection"]["primary"] == "gemini-3.5-flash-lite"
    assert data["model_selection"]["fallback"] == "gemini-3.1-flash-lite"
    assert data["model_selection"]["listed_model_count"] == 34
    contract = data["adapter_contract"]
    assert "VLMAdapter" in contract["adapter_protocol"]["module"]
    assert contract["benchmark_entry_point"]["script"] == "scripts/benchmark_kpis.py"
    assert "aggregate_metrics" in contract["kpi_json_schema"]
    assert data["long_video_stress"]["job_elapsed_s"] == 334.9
    assert data["long_video_stress"]["engine"]["oom_downgrades"] == 0
    assert data["historical_reference"]["label"].startswith("For reference only")
    assert data["tuning_note"]["status"] == "open for review"
    assert data["verifier_architecture"]["status"] == "deferred_to_future_work"
    # Fresh-clone privacy: no keys, tokens, personal paths or credentials in the snapshot.
    for forbidden in ("AIza", "GEMINI_API_KEY=", "C:\\\\Users", "/mnt/c/", "tonig", "/home/", "gho_"):
        assert forbidden not in raw, forbidden


def test_summary_overlays_allowlisted_local_kpis_only(tmp_path: Path) -> None:
    snapshot = {
        "schema": "vlm-admin-benchmarks-v1",
        "title": "fixture",
        "kpi_runs": [],
    }
    snap_path = tmp_path / "snapshot.json"
    snap_path.write_text(json.dumps(snapshot), encoding="utf-8")
    local = tmp_path / "kpis"
    local.mkdir()
    good = {
        "config": {"model": "future-model", "dataset": "cooking", "prompt_mode": "raw", "algorithm_mode": "improved"},
        "aggregate": {"n_units": 2, "event_recall_iou03": 0.75, "temporal_miou": 0.61, "private_note": "do not leak"},
        "runtime": {"total_processing_seconds": 12.5, "peak_vram_mb": 7000, "errors": [], "absolute_path": "C:/secret"},
        "units": [{"private": "x"}],
    }
    (local / "kpi_future_cooking_raw_improved.json").write_text(json.dumps(good), encoding="utf-8")
    (local / "kpi_broken.json").write_text("{not json", encoding="utf-8")
    (local / "other.json").write_text(json.dumps(good), encoding="utf-8")
    summary = get_benchmarks_summary(snapshot_path=snap_path, local_dir=local)
    assert summary["sources"]["snapshot"] == "docs/benchmarks/latest_benchmarks_summary.json"
    assert summary["sources"]["local_overlay_count"] == 1
    assert len(summary["local_overlay"]) == 1
    row = summary["local_overlay"][0]
    assert row["id"] == "future_cooking_raw_improved"
    assert row["model"] == "future-model"
    assert row["event_recall_iou03"] == 0.75
    assert row["total_processing_seconds"] == 12.5
    serialized = json.dumps(row)
    assert "private_note" not in row and "absolute_path" not in row
    assert "units" not in row and "secret" not in serialized


def test_missing_or_malformed_snapshot_is_reported(tmp_path: Path) -> None:
    try:
        get_benchmarks_summary(snapshot_path=tmp_path / "absent.json", local_dir=tmp_path)
    except BenchmarkSnapshotError as exc:
        assert "unavailable" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("missing snapshot must raise")
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema": "wrong"}', encoding="utf-8")
    try:
        load_snapshot(bad)
    except BenchmarkSnapshotError as exc:
        assert "unexpected schema" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("wrong schema must raise")


def test_admin_benchmarks_endpoint_is_admin_only(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    admin_headers = auth_header(admin["access_token"])
    response = auth_client.get("/api/v1/admin/benchmarks", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schema"] == "vlm-admin-benchmarks-v1"
    assert len(body["kpi_runs"]) == 13
    assert body["model_selection"]["primary"] == "gemini-3.5-flash-lite"
    assert body["adapter_contract"]["benchmark_entry_point"]["script"] == "scripts/benchmark_kpis.py"
    assert isinstance(body["local_overlay"], list)
    assert body["sources"]["local_overlay_count"] == len(body["local_overlay"])
    assert "C:\\\\" not in json.dumps(body) and "AIza" not in json.dumps(body)

    for email, role in (("manager@example.com", "dataset_admin"), ("annotator@example.com", "annotator")):
        invitation = invite_user(auth_client, admin["access_token"], email, role=role)
        accepted = accept_invitation(auth_client, invitation["token"], full_name=f"{role} user", password="invited-password")
        forbidden = auth_client.get("/api/v1/admin/benchmarks", headers=auth_header(accepted["access_token"]))
        assert forbidden.status_code == 403, (role, forbidden.text)
        assert forbidden.json()["code"] == "FORBIDDEN"

    assert auth_client.get("/api/v1/admin/benchmarks").status_code == 401


def test_admin_benchmarks_open_in_development_mode(client) -> None:
    response = client.get("/api/v1/admin/benchmarks")
    assert response.status_code == 200
    assert response.json()["schema"] == "vlm-admin-benchmarks-v1"
