"""Real-model smoke test of the VideoJev adapter over the native HTTP API.

Run the API and a worker with ``VLM_VLM_ADAPTER=videojev`` (both need the GPU engine;
see docs/INSTALLATION_MANUAL.md). Unlike scripts/smoke_e2e.py nothing is mocked: it
uploads real videos, runs one native dataset search with the VideoJev adapter, waits
for the worker, reviews the best candidate and builds an OpenLABEL export ZIP.

    python scripts/smoke_videojev.py --base-url http://127.0.0.1:8765 \\
        --action "add salt rice wine soy sauce and corn starch to a bowl and mix" \\
        eval_datasets/demo_short/video.mp4

With authentication enabled, pass ``--token <bearer token>`` (or VLM_API_TOKEN).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx

TERMINAL_SEARCH = {"done", "partial", "failed", "canceled"}
TERMINAL_EXPORT = {"ready", "failed"}


def main() -> int:
    ap = argparse.ArgumentParser(description="Real VideoJev adapter smoke test over the native API")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--action", required=True, help="Natural-language action to localize")
    ap.add_argument("--timeout-min", type=float, default=180.0)
    ap.add_argument("--token", default=os.environ.get("VLM_API_TOKEN", ""))
    ap.add_argument("--adapter", default="videojev", help="Adapter that the worker must have enabled (default videojev)")
    ap.add_argument("--name", default="videojev smoke")
    ap.add_argument("--json-out", type=Path, default=None)
    ap.add_argument("--skip-export", action="store_true")
    ap.add_argument("videos", nargs="+", type=Path)
    a = ap.parse_args()

    headers = {"Authorization": f"Bearer {a.token}"} if a.token else {}
    c = httpx.Client(base_url=f"{a.base_url}/api/v1", timeout=180, headers=headers)
    failures: list[str] = []
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}", flush=True)
        if not ok:
            failures.append(name)

    def fail_if(status: int, text: str, expected: int | tuple[int, ...], label: str) -> bool:
        good = status in ((expected,) if isinstance(expected, int) else expected)
        if not good:
            check(label, False, f"HTTP {status}: {text[:400]}")
        return good

    # Dataset + real video uploads.
    r = c.post("/datasets", json={"name": f"{a.name} {time.strftime('%Y%m%d-%H%M%S')}", "description": "real GPU smoke test"})
    if not fail_if(r.status_code, r.text, 201, "create dataset"): return finish(a, failures, checks, None)
    dataset = r.json()
    uploaded: list[dict[str, Any]] = []
    for video in a.videos:
        with video.open("rb") as handle:
            r = c.post(f"/datasets/{dataset['id']}/videos", files={"file": (video.name, handle, "video/mp4")})
        if not fail_if(r.status_code, r.text, (200, 201), f"upload {video.name}"): return finish(a, failures, checks, None)
        item = r.json()
        uploaded.append(item)
        check(f"upload {video.name} is ready", item.get("status") == "ready", {"video_id": item.get("id"), "status": item.get("status"), "duration": item.get("duration_seconds")})

    # One native search covers all uploaded videos with the real adapter.
    t_start = time.time()
    r = c.post(f"/datasets/{dataset['id']}/searches", json={
        "prompt": a.action, "title": a.name, "adapter_name": a.adapter,
    }, headers={"Idempotency-Key": f"smoke-{int(t_start)}"})
    if not fail_if(r.status_code, r.text, 202, "queue VideoJev search"): return finish(a, failures, checks, None)
    search = r.json()
    search_id = search["id"]
    check(f"search queued with {a.adapter} adapter", search.get("status") in {"queued", "running"}, {"search_id": search_id, "total_videos": search.get("total_videos")})

    deadline = time.time() + a.timeout_min * 60
    detail: dict[str, Any] = search
    progress_samples: list[dict[str, Any]] = []
    while time.time() < deadline:
        r = c.get(f"/searches/{search_id}")
        if r.status_code == 200:
            detail = r.json()
            progress_samples.append({
                "t": round(time.time() - t_start, 2), "status": detail.get("status"),
                "done": detail.get("done_videos"), "running": detail.get("running_videos"),
                "queued": detail.get("queued_videos"), "failed": detail.get("failed_videos"),
                "progress": detail.get("progress"),
            })
            if detail.get("status") in TERMINAL_SEARCH:
                break
        time.sleep(2)
    elapsed_search = round(time.time() - t_start, 3)
    check("search reached a terminal status", detail.get("status") in TERMINAL_SEARCH, {"status": detail.get("status"), "elapsed_s": elapsed_search})
    check("all videos finished", detail.get("total_videos", 0) > 0 and detail.get("done_videos") == detail.get("total_videos"), {k: detail.get(k) for k in ("total_videos", "done_videos", "failed_videos", "queued_videos", "running_videos")})
    check("search captured progress movement", len(progress_samples) >= 1, progress_samples[:3] + progress_samples[-2:])

    # Candidate intervals and reviewable clips.
    r = c.get(f"/searches/{search_id}/candidates")
    candidates = r.json() if r.status_code == 200 else []
    for cand in candidates:
        if cand.get("clip_status") != "ready":
            break
        time.sleep(2)
    if candidates:
        r = c.get(f"/searches/{search_id}/candidates")
        candidates = r.json() if r.status_code == 200 else candidates
    check("candidates returned by native search", bool(candidates), len(candidates))
    max_duration = max((float(v.get("duration_seconds") or 0.0) for v in uploaded), default=0.0)
    check("candidate intervals are valid and ranked", all(
        0 <= x["start_seconds"] < x["end_seconds"] <= max_duration + 0.001
        for x in candidates
    ) and all(candidates[i]["score"] >= candidates[i + 1]["score"] for i in range(len(candidates) - 1))
    if candidates else False, [[x["start_seconds"], x["end_seconds"], round(x["score"], 4)] for x in candidates[:8]])
    check("candidate clips are ready", bool(candidates) and all(x.get("clip_status") == "ready" for x in candidates), sorted({x.get("clip_status") for x in candidates}))

    # Review the top candidate through the native independent annotation endpoint.
    if candidates:
        top = candidates[0]
        r = c.put(f"/candidates/{top['id']}/annotation", json={"verdict": "true_positive", "note": "smoke test"})
        check("annotation stored", r.status_code == 200 and (r.json().get("annotation") or {}).get("verdict") == "true_positive", r.text[:200] if r.status_code != 200 else r.json().get("review_version"))

    export_status = None
    if not a.skip_export:
        r = c.post(f"/datasets/{dataset['id']}/exports", json={"format": "openlabel", "include_unreviewed": False})
        if fail_if(r.status_code, r.text, 202, "queue OpenLABEL export"):
            created = r.json(); export = created.get("export", created)
            export_id = export["id"]
            for _ in range(120):
                r = c.get(f"/exports/{export_id}")
                if r.status_code == 200:
                    export = r.json()
                    if export.get("status") in TERMINAL_EXPORT:
                        break
                time.sleep(2)
            export_status = export.get("status")
            check("export ready with reviewed item(s)", export_status == "ready" and export.get("item_count", 0) >= 1, {"status": export_status, "item_count": export.get("item_count")})
            if export_status == "ready":
                content = c.get(f"/exports/{export_id}/download").content
                z = zipfile.ZipFile(io.BytesIO(content))
                check("archive has manifest, labels and OpenLABEL", {"manifest.json", "labels.csv", "openlabel.json"} <= set(z.namelist()), z.namelist()[:8])

    result = {
        "smoke": "PASSED" if not failures else "FAILED", "failures": failures,
        "base_url": a.base_url, "adapter": a.adapter, "prompt": a.action,
        "search_id": search_id, "dataset_id": dataset["id"], "wall_seconds": round(time.time() - t_start, 3),
        "progress_samples": progress_samples, "candidates": candidates, "export_status": export_status,
        "checks": checks, "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return finish(a, failures, checks, result)


def finish(a: argparse.Namespace, failures: list[str], checks: list[dict[str, Any]], result: dict[str, Any] | None) -> int:
    if result is not None and a.json_out:
        a.json_out.parent.mkdir(parents=True, exist_ok=True)
        a.json_out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("SMOKE", "PASSED" if not failures else "FAILED: " + ", ".join(failures), flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
