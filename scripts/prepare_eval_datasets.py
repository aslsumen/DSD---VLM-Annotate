r"""Phase 0 local evaluation prep: manifest, 10/20/30-min composites and demo clip.

Run from the repository root with the root venv (it only needs imageio-ffmpeg, already a
backend dependency):
    .venv\Scripts\python.exe scripts\prepare_eval_datasets.py

Inputs (ignored, prepared in Phase 0): eval_datasets/cooking/videos/<id>.mp4 and
eval_datasets/driving/videos/<id>.mp4, with the held-out selections under
video_grounding/benchmarks/.  Outputs (ignored):
  eval_datasets/datasets_manifest.json
  eval_datasets/demo_short/{video.mp4,prompts.json,gt.json}
  eval_datasets/long_videos/long_{10,20,30}min/{video.mp4,prompts.json,gt.json}

The composites are 854x480/30 fps, H.264, no audio.  Each is nested from the same ordered
YouCook2 sources: full normalised clips plus one frame-exact partial tail, so durations
are exactly 600/1200/1800 s and GT events are offset then clipped to the visible source
segment.  Temporary normalised clips stay under .audit-tmp/eval_prep (ignored) and are
reused on rerun.  No network call and no model inference is performed.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval_datasets"
TMP = ROOT / ".audit-tmp" / "eval_prep"
NORM = TMP / "norm"
NORM.mkdir(parents=True, exist_ok=True)
YC_JSON = ROOT / "video_grounding/benchmarks/heldout_youcook2.json"
ROAD_JSON = ROOT / "video_grounding/benchmarks/heldout_road.json"
YC = json.loads(YC_JSON.read_text(encoding="utf-8"))
ROAD = json.loads(ROAD_JSON.read_text(encoding="utf-8"))
FPS = 30
VF = "scale=854:480:force_original_aspect_ratio=decrease,pad=854:480:(ow-iw)/2:(oh-ih)/2,fps=30,format=yuv420p"
ENC = ["-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-g", "60", "-keyint_min", "60", "-sc_threshold", "0", "-movflags", "+faststart"]


import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def run(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", check=False)
    if check and r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({r.returncode}): {r.stderr[-1200:]}")
    return r


def probe(path: Path) -> dict:
    r = subprocess.run([FFMPEG, "-hide_banner", "-progress", "pipe:1", "-nostats", "-i", str(path),
                        "-map", "0:v:0", "-c", "copy", "-f", "null", "-"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", check=False)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-1200:])
    frames = None
    for line in r.stdout.splitlines():
        if line.startswith("frame="):
            try: frames = int(line.split("=", 1)[1])
            except ValueError: pass
    dm = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
    if not dm:
        raise RuntimeError("no duration: " + r.stderr[-500:])
    dur = int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))
    vm = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", r.stderr)
    fpsm = re.search(r"(\d+(?:\.\d+)?) fps", r.stderr)
    return {"duration": round(frames / FPS, 6) if frames else dur, "duration_header": dur,
            "width": int(vm.group(1)) if vm else None, "height": int(vm.group(2)) if vm else None,
            "fps": float(fpsm.group(1)) if fpsm else None, "frames": frames, "codec": "h264"}


def normalize_full(src: Path, dst: Path, frames: int | None = None, start: float | None = None) -> dict:
    if dst.exists() and frames is None and start is None:
        try:
            info = probe(dst)
            if info["frames"] and info["frames"] > 0:
                return info
        except Exception:  # noqa: BLE001, S110
            pass
    args = ["-loglevel", "error", "-y"]
    if start is not None:
        args += ["-ss", f"{start:.6f}"]
    args += ["-i", str(src.resolve()), "-vf", VF]
    if frames is not None:
        args += ["-frames:v", str(frames)]
    args += ENC + [str(dst.resolve()) + ".tmp.mp4"]
    run(args)
    tmp = Path(str(dst) + ".tmp.mp4")
    tmp.replace(dst)
    return probe(dst)


def wsl_path(p: Path) -> str:
    return str(p.resolve()).replace('\\', '/')


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def mk_demo() -> dict:
    out = EVAL / "demo_short"
    out.mkdir(parents=True, exist_ok=True)
    video_id = "4nxbRG6-sfw"
    src = EVAL / "cooking/videos" / f"{video_id}.mp4"
    assert src.exists(), src
    prompt = next(p["text"] for p in next(v for v in YC["videos"] if v["id"] == video_id)["prompts"] if p["query_id"] == "s0")
    clip_start, clip_end = 10.0, 50.0   # 40 s real cooking action s0 (source GT 15..45 s)
    frames = round((clip_end - clip_start) * FPS)
    dst = out / "video.mp4"
    info = normalize_full(src, dst, frames=frames, start=clip_start)
    assert 15 <= info["duration"] <= 45, info
    event_rel = [15.0 - clip_start, 45.0 - clip_start]
    prompts = [{"query_id": "s0", "text": prompt}]
    gt = {
        "schema": "vlm-annotate-gt-v1",
        "dataset": "demo_short",
        "video": "video.mp4",
        "duration_sec": round(frames / FPS, 6),
        "fps": FPS,
        "prompts": prompts,
        "events": [{"query_id": "s0", "start_sec": event_rel[0], "end_sec": event_rel[1], "video": video_id, "source_query_id": "s0"}],
        "offsets": {video_id: 0.0},
        "segments": [{"video": video_id, "source_start_sec": clip_start, "source_end_sec": clip_end,
                      "offset_sec": 0.0, "duration_sec": round(frames / FPS, 6), "frames": frames}],
        "provenance": {
            "source_dataset": "cooking/YouCook2 validation (heldout_youcook2.json)",
            "source_video": f"cooking/videos/{video_id}.mp4",
            "source_event": {"query_id": "s0", "start_sec": 15.0, "end_sec": 45.0},
            "normalization": "854x480, 30 fps, H.264/AAC removed, 40 s from source 10..50 s",
        },
    }
    (out / "prompts.json").write_text(json.dumps(prompts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "gt.json").write_text(json.dumps(gt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("demo_short", info, flush=True)
    return {"info": info, "gt": gt}


def mk_long() -> dict:
    out_root = EVAL / "long_videos"
    out_root.mkdir(parents=True, exist_ok=True)
    # Order: heldout order; every full prefix video is normalised once and reused by 10/20/30 min.
    ordered = list(YC["videos"])
    full_infos: dict[str, dict] = {}
    norm_path: dict[str, Path] = {}
    # Build 10/20/30 min nested composites: full normalised videos + one frame-exact partial tail.
    results = {}
    targets = [("long_10min", 600), ("long_20min", 1200), ("long_30min", 1800)]
    for name, seconds in targets:
        target_frames = seconds * FPS
        used: list[tuple[dict, Path, int, float, int | None]] = []
        total_frames = 0
        for v in ordered:
            if total_frames >= target_frames:
                break
            vid = v["id"]
            src = EVAL / "cooking/videos" / f"{vid}.mp4"
            assert src.exists(), src
            if vid not in norm_path:
                np = NORM / f"{vid}.mp4"
                if np.exists():
                    info = probe(np)
                else:
                    info = normalize_full(src, np)
                norm_path[vid], full_infos[vid] = np, info
            info = full_infos[vid]
            full_frames = info["frames"] or round(info["duration"] * FPS)
            remaining = target_frames - total_frames
            if full_frames <= remaining:
                used.append((v, norm_path[vid], full_frames, 0.0, None))
                total_frames += full_frames
            else:
                part = TMP / f"partial_{name}_{vid}.mp4"
                pinfo = normalize_full(src, part, frames=remaining, start=0.0)
                pframes = pinfo["frames"] or remaining
                assert pframes == remaining, (pinfo, remaining)
                used.append((v, part, remaining, 0.0, remaining))
                total_frames += remaining
        assert total_frames == target_frames, (name, total_frames, target_frames)
        d = out_root / name
        d.mkdir(parents=True, exist_ok=True)
        concat = TMP / f"{name}_concat.txt"
        concat.write_text("\n".join(f"file '{wsl_path(p)}'" for _, p, _, _, _ in used) + "\n", encoding="utf-8")
        if name == "long_10min" and (d / "video.mp4").exists():
            # verify existing if resuming
            pass
        run(["-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", wsl_path(concat), "-c", "copy", wsl_path(d / "video.mp4")])
        out_info = probe(d / "video.mp4")
        assert out_info["frames"] == target_frames, (name, out_info, target_frames)
        assert abs(out_info["duration"] - seconds) < 0.2, (name, out_info)
        prompts: list[dict] = []
        events: list[dict] = []
        offsets: dict[str, float] = {}
        segments: list[dict] = []
        t = 0.0
        for v, p, nframes, start, used_frames in used:
            vid = v["id"]
            dur = nframes / FPS
            offsets[vid] = t
            segments.append({"video": vid, "offset_sec": t, "duration_sec": dur, "frames": nframes,
                             "normalized_source": str(norm_path[vid].relative_to(ROOT)).replace("\\", "/"),
                             "partial": used_frames is not None,
                             "source_start_sec": start, "source_end_sec": start + dur})
            for p0 in v["prompts"]:
                prompts.append({"query_id": f"{vid}:{p0['query_id']}", "text": p0["text"], "source_video": vid, "source_query_id": p0["query_id"]})
            for ev in v["events"]:
                if ev["start_sec"] >= start + dur:
                    continue
                s = max(0.0, ev["start_sec"] - start)
                e = min(dur, ev["end_sec"] - start)
                if e <= s:
                    continue
                events.append({"query_id": f"{vid}:{ev['query_id']}", "start_sec": round(t + s, 6), "end_sec": round(t + e, 6),
                               "video": vid, "source_query_id": ev["query_id"], "source_start_sec": ev["start_sec"], "source_end_sec": ev["end_sec"]})
            t += dur
        assert abs(t - seconds) < 1e-6
        gt = {
            "schema": "vlm-annotate-gt-v1", "dataset": name, "video": "video.mp4",
            "duration_sec": seconds, "fps": FPS, "prompts": prompts, "events": events,
            "offsets": offsets, "segments": segments,
            "provenance": {
                "source_dataset": "cooking/YouCook2 validation (heldout_youcook2.json)",
                "composition": "ordered full normalised sources + one frame-exact partial tail at the target duration",
                "derived_from": "eval_datasets/cooking/videos/*.mp4",
                "normalization": "854x480, 30 fps, H.264, no audio; concatenated with stream copy",
                "target_seconds": seconds,
            },
        }
        (d / "prompts.json").write_text(json.dumps(prompts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (d / "gt.json").write_text(json.dumps(gt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        results[name] = {"info": out_info, "gt": gt, "segments": segments, "events": len(events), "prompts": len(prompts)}
        print(name, out_info, "events", len(events), "prompts", len(prompts), "segments", [s["video"] for s in segments], flush=True)
    return results


def mk_manifest(demo: dict, longs: dict) -> dict:
    cooking_videos = []
    for v in YC["videos"]:
        p = EVAL / "cooking/videos" / f"{v['id']}.mp4"
        assert p.exists(), p
        cooking_videos.append({"id": v["id"], "path": f"cooking/videos/{p.name}", "size_bytes": p.stat().st_size,
                               "duration_seconds": v["duration"], "subset": v.get("subset"), "recipe_type": v.get("recipe_type"),
                               "prompts": len(v["prompts"]), "events": len(v["events"])})
    driving_videos = []
    for v in ROAD["videos"]:
        p = EVAL / "driving/videos" / f"{v['id']}.mp4"
        assert p.exists(), p
        driving_videos.append({"id": v["id"], "path": f"driving/videos/{p.name}", "size_bytes": p.stat().st_size,
                               "duration_seconds": v["duration"], "split": v.get("split"), "events": len(v["events"])})
    def ds_summary(vs):
        return {"count": len(vs), "size_bytes": sum(x["size_bytes"] for x in vs),
                "duration_seconds": round(sum(x["duration_seconds"] for x in vs), 2),
                "events": sum(x.get("events", 0) for x in vs),
                "prompts": sum(x.get("prompts", 0) for x in vs)}
    long_entries = {}
    for name, res in longs.items():
        d = EVAL / "long_videos" / name
        gt = res["gt"]
        long_entries[name] = {
            "dir": f"long_videos/{name}", "video": f"long_videos/{name}/video.mp4",
            "prompts": f"long_videos/{name}/prompts.json", "gt": f"long_videos/{name}/gt.json",
            "duration_seconds": gt["duration_sec"], "fps": FPS,
            "size_bytes": (d / "video.mp4").stat().st_size,
            "gt_size_bytes": (d / "gt.json").stat().st_size,
            "events": len(gt["events"]), "prompts_count": len(gt["prompts"]),
            "prompt_ids": [p["query_id"] for p in gt["prompts"]],
            "segments": gt["segments"], "offsets": gt["offsets"],
            "gt_sha256": sha256(d / "gt.json"),
        }
    demo_dir = EVAL / "demo_short"
    manifest = {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "root": "eval_datasets",
        "prepared_by": "scripts/prepare_eval_datasets.py (Phase 0 local prep; Session 1)",
        "normalized_gt": {
            "schema": "vlm-annotate-gt-v1",
            "fields": ["query_id", "start_sec", "end_sec"], "units": "seconds, source-video-relative, half-open [start, end)",
            "cooking_source": "video_grounding/benchmarks/heldout_youcook2.json",
            "driving_source": "video_grounding/benchmarks/heldout_road.json",
            "cooking_gt_sha256": sha256(YC_JSON), "driving_gt_sha256": sha256(ROAD_JSON),
        },
        "datasets": {
            "cooking": {
                "source": "YouCook2 validation selection (heldout_youcook2.json), downloaded from HF lccshunli/youcook2-videos-only revision c6953ae7bcae24704957def5c1b1c4c879644ab2",
                "root": "cooking/videos", "selection": "video_grounding/benchmarks/heldout_youcook2.json",
                "summary": ds_summary(cooking_videos), "videos": cooking_videos,
                "license_note": "Public research dataset mirror; verify YouCook2 terms before redistribution. Local eval only.",
            },
            "driving": {
                "source": "Oxford RobotCar ROAD (all 20 held-out drives from heldout_road.json; downloaded via gdown from the ROAD drive IDs)",
                "root": "driving/videos", "selection": "video_grounding/benchmarks/heldout_road.json",
                "summary": {**ds_summary(driving_videos), "prompts": len(ROAD["prompts"]), "prompt_scope": "global per video"},
                "prompts": ROAD["prompts"], "videos": driving_videos,
                "license_note": "Oxford RobotCar Dataset terms apply (research use); local eval only.",
            },
            "long_videos": {
                "source": "Derived from cooking/YouCook2 sources; nested ordered composites with exact GT offsets/clipping",
                "root": "long_videos", "composites": long_entries,
                "summary": {"count": len(long_entries), "size_bytes": sum(x["size_bytes"] for x in long_entries.values()),
                            "duration_seconds": sum(x["duration_seconds"] for x in long_entries.values()),
                            "events": sum(x["events"] for x in long_entries.values())},
                "license_note": "Derived from public YouCook2 sources; local eval only.",
            },
            "demo_short": {
                "source": "40 s real cooking clip from YouCook2 4nxbRG6-sfw (source 10..50 s), one clear action s0",
                "root": "demo_short", "video": "demo_short/video.mp4", "prompts_file": "demo_short/prompts.json", "gt": "demo_short/gt.json",
                "duration_seconds": demo["gt"]["duration_sec"], "fps": FPS,
                "size_bytes": (demo_dir / "video.mp4").stat().st_size, "gt_size_bytes": (demo_dir / "gt.json").stat().st_size,
                "events": len(demo["gt"]["events"]), "prompts_count": len(demo["gt"]["prompts"]),
                "summary": {"count": 1, "size_bytes": (demo_dir / "video.mp4").stat().st_size,
                            "duration_seconds": demo["gt"]["duration_sec"], "events": len(demo["gt"]["events"]), "prompts": len(demo["gt"]["prompts"])},
                "prompt_ids": [p["query_id"] for p in demo["gt"]["prompts"]],
                "gt_sha256": sha256(demo_dir / "gt.json"),
                "license_note": "Derived from public YouCook2 4nxbRG6-sfw; local eval only.",
            },
        },
    }
    (EVAL / "datasets_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("manifest datasets:", json.dumps({k: v.get("summary", {}) for k, v in manifest["datasets"].items()}), flush=True)
    return manifest


if __name__ == "__main__":
    t0 = time.time()
    demo = mk_demo()
    longs = mk_long()
    mk_manifest(demo, longs)
    print("DONE in", round(time.time() - t0, 1), "s", flush=True)


