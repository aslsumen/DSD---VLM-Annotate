#!/usr/bin/env python3
"""Assemble the subtitled VLM Annotate demo film from recorded UI frames + cards.

Pipeline
--------
1. Reads eval_results/demo_video/timeline.json (raw frame timestamps + event marks
   emitted by frontend/qa/record_demo_video.cjs).
2. Renders the title / algorithm / adapter / timings / export / closing / mobile-bg
   cards at 1280x720 with the installed Chromium (frontend/qa/render_demo_cards.cjs).
3. Encodes every recorded context from its JPEG frames at 30 fps (mobile 390x844
   capture is framed inside 1280x720), concatenates cards + live UI segments.
4. Builds a millisecond-synced SRT (max 2 lines/cue, validated reading speed),
   then encodes:
     - vlm_annotate_full_demo_clean.mp4       1280x720 30 fps H.264 yuv420p, no subtitles
     - vlm_annotate_full_demo_subtitled.mp4   same + burned-in English subtitles
     - vlm_annotate_full_demo_whatsapp.mp4    1280x720 H.264 yuv420p + subtitles, <= 15 MB
5. Probes all three with ffprobe, extracts 12-16 QA frames across all 7 scenes, and
   writes the assembled manifest + enriched timeline.

FFmpeg/libass runs from the `.srt` directory with relative POSIX paths (avoids
Windows libass drive-colon escaping); root `.venv` bundles ffmpeg with libx264 +
libass (`imageio_ffmpeg`), so no WSL child process or download is needed.
No binaries are committed: everything lands under gitignored eval_results/demo_video/.

One-line regeneration from the repo root (expect ~4-5 min on this laptop):
    node frontend/qa/record_demo_video.cjs && .venv\\Scripts\\python.exe scripts\\build_demo_video.py
"""
from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "eval_results" / "demo_video"
BUILD = DEMO / "build"
CARDS = DEMO / "cards"
RAW = DEMO / "raw"
QA_FRAMES = DEMO / "qa_frames"
TIMELINE = DEMO / "timeline.json"
SRT = DEMO / "vlm_annotate_full_demo.srt"

OUT_CLEAN = DEMO / "vlm_annotate_full_demo_clean.mp4"
OUT_SUB = DEMO / "vlm_annotate_full_demo_subtitled.mp4"
OUT_WA = DEMO / "vlm_annotate_full_demo_whatsapp.mp4"

W, H, FPS = 1280, 720, 30

try:  # Root .venv bundles an ffmpeg with libx264 + libass; no WSL child needed.
    import imageio_ffmpeg

    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # pragma: no cover - fallback for non-Windows teammates
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

# Ordered film plan. Durations are for generated cards; recorded segments use
# their real wall-clock frame duration from timeline.json.
PLAN: list[dict[str, Any]] = [
    {"kind": "card", "id": "card_00_title", "scene": 1, "image": "cards/card_00_title.png", "duration": 9.5, "label": "Title card"},
    {"kind": "card", "id": "card_01_access", "scene": 1, "image": "cards/card_01_access.png", "duration": 9.5, "label": "Access control & roles"},
    {"kind": "seg", "id": "s1_access", "scene": 1},
    {"kind": "card", "id": "card_02_pipeline", "scene": 2, "image": "cards/card_02_pipeline.png", "duration": 26.0, "label": "VLM algorithm pipeline"},
    {"kind": "card", "id": "card_02_adapters", "scene": 2, "image": "cards/card_02_adapters.png", "duration": 15.0, "label": "Adapter interface"},
    {"kind": "seg", "id": "s2_new_search", "scene": 2},
    {"kind": "seg", "id": "s3_progress", "scene": 3},
    {"kind": "card", "id": "card_03_async", "scene": 3, "image": "cards/card_03_async.png", "duration": 13.0, "label": "Async job contract"},
    {"kind": "card", "id": "card_03_timings", "scene": 3, "image": "cards/card_03_timings.png", "duration": 17.0, "label": "Real measured timings"},
    {"kind": "seg", "id": "s4_benchmarks", "scene": 4},
    {"kind": "seg", "id": "s5a_review", "scene": 5},
    {"kind": "seg", "id": "s5b_stale", "scene": 5},
    {"kind": "seg", "id": "s5c_bruno", "scene": 5},
    {"kind": "seg", "id": "s5d_mobile", "scene": 5},
    {"kind": "seg", "id": "s5e_inactivity", "scene": 5},
    {"kind": "seg", "id": "s6_export", "scene": 6},
    {"kind": "card", "id": "card_06_zip", "scene": 6, "image": "cards/card_06_zip.png", "duration": 15.0, "label": "Real export verification"},
    {"kind": "card", "id": "card_07_closing", "scene": 7, "image": "cards/card_07_closing.png", "duration": 16.0, "label": "Closing summary"},
]

SCENE_TITLES = {
    1: "Intro card & access control",
    2: "AI pipeline, adapters & Auto-Refine Prompt",
    3: "Async queue, progress, cancel/restart & real timings",
    4: "Admin Benchmarks & real-model evidence",
    5: "Precision review, multi-tab/multi-user protection & mobile",
    6: "Exports, ML formats, review consolidation & privacy",
    7: "Closing summary",
}

# Subtitle cues. Anchors are either a millisecond offset on the card (seconds or
# fraction 0..1 for cards) or an event name recorded by record_demo_video.cjs.
# Each cue is auto-wrapped to max 2 lines, at most 56 characters per line.
CUES: list[tuple[str, Any, Any, str]] = [
    # Scene 1 — title + access card
    ("card_00_title", 0.03, 0.48, "VLM Annotate — end-to-end walkthrough."),
    ("card_00_title", 0.50, 0.97, "Real VLM proposals, human review and privacy-safe exports."),
    ("card_01_access", 0.03, 0.48, "Three global roles; dataset membership scopes what each annotator opens."),
    ("card_01_access", 0.50, 0.97, "Single-use invites and reset links; a 2-hour inactivity timeout signs users out."),
    # Scene 1 — live access control
    ("s1_access", 0.0, "login_filled", "Admin signs in with enforced accounts."),
    ("s1_access", "login_filled", "reset_modal", "Three global roles: Administrator, Dataset Administrator, Annotator."),
    ("s1_access", "reset_modal", "invite_dialog", "Reset link: single-use, expires in 30 min, shown once."),
    ("s1_access", "invite_dialog", "dataset_members", "Invites create Anna and Bruno — independent annotators."),
    ("s1_access", "dataset_members", 1.0, "Membership scopes visibility; invite links shared manually."),

    # Scene 2 — VLM pipeline card
    ("card_02_pipeline", 0.02, 0.24, "A prompt becomes temporal candidates: slide 30-second windows every 20 seconds."),
    ("card_02_pipeline", 0.25, 0.49, "Sample frames, score each window with a VLM, then fuse overlap onto a 0.5-second grid."),
    ("card_02_pipeline", 0.50, 0.74, "Edge-weighted smoothing plus hysteresis with min_event_score keeps recall-first intervals."),
    ("card_02_pipeline", 0.75, 0.98, "Boundary refinement turns candidates into frame-accurate clips for human verification."),

    # Scene 2 — adapters card
    ("card_02_adapters", 0.03, 0.34, "VideoJev-4B runs locally: probability curves; no video leaves the machine."),
    ("card_02_adapters", 0.35, 0.68, "Gemini 3.5-flash-lite uses downscaled frame batches; 3.1-flash-lite is audited fallback."),
    ("card_02_adapters", 0.69, 0.97, "One VLMAdapter contract: name, version, requires_gpu, is_available(), propose()."),

    # Scene 2 — New Search / upload / cached real Auto-Refine
    ("s2_new_search", 0.0, "new_search", "Upload the real 40 s clip — mock detections, clearly labelled."),
    ("s2_new_search", "new_search", "refine_applied", "No Qwen; one click previews a real cached Gemini rewrite."),
    ("s2_new_search", "refine_applied", 1.0, "Apply keeps every ingredient and the mixing action."),

    # Scene 3 — progressive async batch + cancel/restart
    ("s3_progress", 0.0, "progress_visible", "Progressive review while the batch still runs."),
    ("s3_progress", "progress_visible", "canceled", "Cancel search stops queued work; Canceled shows explicit counts."),
    ("s3_progress", "canceled", "retried", "Retry canceled re-queues remaining videos — no stuck jobs."),
    ("s3_progress", "retried", 1.0, "Reload reconnects; real GPU jobs use the same path."),

    # Scene 3 — async architecture card
    ("card_03_async", 0.02, 0.26, "Search returns 202 immediately: one durable job per video."),
    ("card_03_async", 0.27, 0.52, "Lease + heartbeat protect jobs; stages persist on the server."),
    ("card_03_async", 0.53, 0.76, "Cancel stops queued work; Retry keeps finished videos."),
    ("card_03_async", 0.77, 0.98, "Reload rebuilds progress from the API."),

    # Scene 3 — real timings card
    ("card_03_timings", 0.02, 0.26, "40 s demo: 386 s total, including a 250 s first-process load."),
    ("card_03_timings", 0.27, 0.52, "Long 10-minute search: 334.9 s, 7,556.76 MB peak, zero OOM."),
    ("card_03_timings", 0.53, 0.76, "Live Gemini: 5–17 s per clip; no local VRAM, quota-bound."),
    ("card_03_timings", 0.77, 0.98, "53-video rerun and 20/30-minute runs were not executed."),

    # Scene 4 — Admin Benchmarks
    ("s4_benchmarks", 0.0, "kpi_table", "Admin → Benchmarks: read-only, admin-only, served from a committed snapshot."),
    ("s4_benchmarks", "kpi_table", "tuning", "13 real runs: VideoJev baseline/improved/refined and live Gemini raw/refined."),
    ("s4_benchmarks", "tuning", "model_audit", "Baseline matched or beat improved on all three real clips."),
    ("s4_benchmarks", "model_audit", "ab_examples", "34 models audited: 3.5-lite primary, 3.1-lite fallback; 2026-12-04 is historical."),
    ("s4_benchmarks", "ab_examples", "long_stress", "Raw→refined: demo Gemini +0.690 IoU; clips mixed."),
    ("s4_benchmarks", "long_stress", "contract", "Long stress: 30 coarse + 7 refine windows, best IoU 0.467, two FPs."),
    ("s4_benchmarks", "contract", 1.0, "Protocol, benchmark CLI, schema; a new model still needs an adapter."),

    # Scene 5a — Anna desktop
    ("s5a_review", 0.0, "played_interval", "Anna opens her accepted candidate: thumbnails, synced timeline."),
    ("s5a_review", "played_interval", "frame_step_set_start", "Play selected interval is bounded; full context checks surroundings."),
    ("s5a_review", "frame_step_set_start", "saved", "Frame step and Set Start / End snap bounds to real frames."),
    ("s5a_review", "saved", 1.0, "Note and verdict saved for Anna."),

    # Scene 5b — stale 412
    ("s5b_stale", 0.0, "draft_typed", "Tab B edits a draft note."),
    ("s5b_stale", "draft_typed", 1.0, "Tab A saves first; stale Tab B gets 412 and its draft is preserved."),

    # Scene 5c — Bruno independent
    ("s5c_bruno", 0.0, "saved_independent", "Bruno opens the same candidate as unreviewed — empty note, zero leakage."),
    ("s5c_bruno", "saved_independent", 1.0, "Independent rejection and note saved."),

    # Scene 5d — mobile
    ("s5d_mobile", 0.0, "mobile_play", "Mobile 390×844: same review flow, no overflow, touch targets ≥44 px."),
    ("s5d_mobile", "mobile_play", 1.0, "Bounded playback and frame stepping stay usable."),

    # Scene 5e — inactivity
    ("s5e_inactivity", 0.0, "notice_visible", "Short-timeout sub-run: idle past the test window, next request returns 401."),
    ("s5e_inactivity", "notice_visible", 1.0, "Readable banner explains the sign-out; sign in again."),

    # Scene 6 — Export UI
    ("s6_export", 0.0, "export_view", "Export: OpenLABEL plus ActivityNet / THUMOS."),
    ("s6_export", "export_view", "export_ready", "Rejected candidates export as negatives; worker builds the THUMOS ZIP."),
    ("s6_export", "export_ready", 1.0, "Each candidate exports its latest saved verdict; multi-reviewer adjudication is deferred."),

    # Scene 6 — real export verification card
    ("card_06_zip", 0.03, 0.28, "Real exports: OpenLABEL, ActivityNet and THUMOS ZIPs, 3.39 MB each."),
    ("card_06_zip", 0.29, 0.53, "All carry final clips, canonical labels, no duplicate action names."),
    ("card_06_zip", 0.54, 0.77, "No account PII; only annotation_count; note policy documented."),
    ("card_06_zip", 0.78, 0.98, "Adjudication is deferred; each candidate uses its latest saved verdict."),

    # Scene 7 — closing
    ("card_07_closing", 0.02, 0.33, "Final MVP: 501 backend, 323 frontend and 97 engine tests pass; zero open critical defects."),
    ("card_07_closing", 0.34, 0.66, "Real evidence is traceable: Admin Benchmarks, real-model smoke and a verified demo bundle."),
    ("card_07_closing", 0.67, 0.98, "Run it live, split speaking parts, explain the algorithm — and keep this film as backup."),
]

def wsl_path(path: Path) -> str:
    text = str(path.resolve()).replace("\\", "/")
    if len(text) >= 2 and text[1] == ":":
        text = "/mnt/" + text[0].lower() + text[2:]
    return text


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 900, env: dict[str, str] | None = None) -> None:
    result = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, errors="replace", timeout=timeout, env=env)
    if result.returncode != 0:
        raise RuntimeError(f"command failed ({result.returncode}): {' '.join(cmd[:8])}...\nSTDOUT:\n{result.stdout[-2000:]}\nSTDERR:\n{result.stderr[-3500:]}")


def run_media(tool: str, args: list[str], cwd: Path, timeout: int = 900) -> str:
    """Run ffmpeg from the gitignored demo directory using relative POSIX paths.

    Running with cwd=eval_results/demo_video and the bare SRT filename avoids
    Windows libass drive-colon escaping. The bundled ffmpeg includes libass and
    libx264; WSL is not invoked from Python children (sandbox blocks it), and
    final verification still runs `ffprobe` from WSL for independent geometry.
    """
    target = FFMPEG if tool == "ffmpeg" else (shutil.which(tool) or tool)
    cmd = [target, "-y", "-hide_banner", "-loglevel", "error", *map(str, args)]
    result = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, errors="replace", timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(f"{tool} failed ({result.returncode})\nSTDOUT:\n{result.stdout[-2500:]}\nSTDERR:\n{result.stderr[-4500:]}")
    return result.stdout


def probe(path: Path) -> dict[str, Any]:
    # imageio's bundle has no ffprobe; parse ffmpeg's own stream header output.
    rel = str(path.relative_to(DEMO))
    result = subprocess.run([FFMPEG, "-hide_banner", "-i", rel], cwd=str(DEMO),
                            capture_output=True, text=True, errors="replace", timeout=120)
    out = result.stderr
    video_line = next((line.strip() for line in out.splitlines() if "Video:" in line), "")
    dur_match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    dur_s = (int(dur_match.group(1)) * 3600 + int(dur_match.group(2)) * 60 + float(dur_match.group(3))) if dur_match else 0.0
    codec = re.search(r"Video: (\w+)", video_line)
    dims = re.search(r"(\d{2,5})x(\d{2,5})", video_line)
    fps_m = re.search(r"([\d.]+) fps", video_line)
    pix_m = re.search(r"\b(yuv\d+p|yuvj\d+p|rgb\d+|gray)\b", video_line)
    br_m = re.search(r"bitrate: (\d+) kb/s", out)
    size = path.stat().st_size
    return {
        "path": str(path.relative_to(ROOT)).replace("\\", "/"),
        "codec": codec.group(1) if codec else None,
        "width": int(dims.group(1)) if dims else 0,
        "height": int(dims.group(2)) if dims else 0,
        "pix_fmt": pix_m.group(1) if pix_m else None,
        "fps": round(float(fps_m.group(1)), 3) if fps_m else 0.0,
        "duration_s": round(dur_s, 3),
        "bytes": size,
        "mb": round(size / (1024 * 1024), 2),
        "video_bitrate_kbps": round(float(br_m.group(1)), 1) if br_m else None,
    }


def srt_time(ms: int) -> str:
    ms = max(0, int(round(ms)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{millis:03d}"


def main() -> None:
    if not TIMELINE.is_file():
        raise SystemExit("timeline.json missing — run `node frontend/qa/record_demo_video.cjs` first.")
    timeline = json.loads(TIMELINE.read_text(encoding="utf-8"))
    rec = {seg["id"]: seg for seg in timeline["segments"]}
    missing = [item["id"] for item in PLAN if item["kind"] == "seg" and item["id"] not in rec]
    if missing:
        raise SystemExit(f"recorded segments missing from timeline.json: {missing}")

    BUILD.mkdir(parents=True, exist_ok=True)
    QA_FRAMES.mkdir(parents=True, exist_ok=True)
    for old in QA_FRAMES.glob("*.png"):
        old.unlink()

    # 1. Render cards with the installed Chromium.
    node = shutil.which("node") or "node"
    # Chromium's Playwright launcher needs a writable artifact temp; the host
    # sandbox blocks Python children from creating dirs under %TEMP%, so point
    # TEMP/TMP at the gitignored workspace tmp/ for this child only.
    pw_temp = ROOT / "tmp" / "demo-pw-temp"
    pw_temp.mkdir(parents=True, exist_ok=True)
    card_env = dict(os.environ)
    card_env.update({"TEMP": str(pw_temp), "TMP": str(pw_temp), "TMPDIR": str(pw_temp)})
    run([node, str(ROOT / "frontend" / "qa" / "render_demo_cards.cjs"), str(CARDS)], cwd=ROOT, env=card_env)
    for item in PLAN:
        if item["kind"] == "card" and not (DEMO / item["image"]).is_file():
            raise SystemExit(f"missing card image: {item['image']}")

    # 2. Encode every planned segment to 1280x720 30 fps H.264 yuv420p.
    assembled: list[dict[str, Any]] = []
    segment_files: list[str] = []
    cursor_ms = 0
    for idx, item in enumerate(PLAN):
        seg_id = item["id"]
        out_rel = f"build/seg_{idx:02d}_{seg_id}.mp4"
        out_path = DEMO / out_rel
        scene = int(item["scene"])
        if item["kind"] == "card":
            duration_ms = int(round(float(item["duration"]) * 1000))
            dur = f"{duration_ms / 1000:.3f}"
            run_media("ffmpeg", ["-loop", "1", "-framerate", str(FPS), "-t", dur, "-i", item["image"],
                                 "-vf", f"scale={W}:{H},format=yuv420p", "-r", str(FPS),
                                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "15",
                                 "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
                                 "-g", str(FPS * 2), "-an", out_rel], DEMO)
        else:
            seg = rec[seg_id]
            frames = seg["frames"]
            if len(frames) < 3:
                raise SystemExit(f"segment {seg_id} has too few frames")
            duration_ms = int(seg["duration_ms"])
            # Concatenation list of JPEG frames with measured per-frame durations.
            lines = ["ffconcat version 1.0"]
            for i, frame in enumerate(frames):
                nxt = frames[i + 1]["t_ms"] if i + 1 < len(frames) else duration_ms
                hold = max(40, nxt - frame["t_ms"])
                rel = f"../raw/{seg_id}/{frame['file']}"
                lines.append(f"file '{rel}'")
                lines.append(f"duration {hold / 1000:.3f}")
            lines.append(f"file '../raw/{seg_id}/{frames[-1]['file']}'")
            concat_path = BUILD / f"frames_{seg_id}.ffconcat"
            concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            concat_rel = f"build/{concat_path.name}"
            if seg.get("mobile"):
                # Frame the 390x844 mobile capture inside the 1280x720 film canvas.
                bg_dur = f"{duration_ms / 1000:.3f}"
                run_media("ffmpeg", ["-loop", "1", "-framerate", str(FPS), "-t", bg_dur, "-i", "cards/card_mobile_bg.png",
                                     "-f", "concat", "-safe", "0", "-i", concat_rel,
                                     "-filter_complex",
                                     f"[1:v]fps={FPS},scale=-2:664[phone];[0:v][phone]overlay=x=(main_w-overlay_w)/2:y=(main_h-overlay_h)/2:shortest=1,format=yuv420p[v]",
                                     "-map", "[v]", "-r", str(FPS), "-t", bg_dur,
                                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
                                     "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
                                     "-g", str(FPS * 2), "-an", out_rel], DEMO)
            else:
                run_media("ffmpeg", ["-f", "concat", "-safe", "0", "-i", concat_rel,
                                     "-vf", f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x101417,format=yuv420p",
                                     "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
                                     "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
                                     "-g", str(FPS * 2), "-an", out_rel], DEMO)
        probed = probe(out_path)
        real_ms = int(round(probed["duration_s"] * 1000))
        if abs(real_ms - duration_ms) > 250:
            print(f"note: {seg_id} duration planned {duration_ms} ms, probed {real_ms} ms; using probed", flush=True)
        events = []
        if item["kind"] == "seg":
            events = [{"name": e["name"], "t_ms": int(round(e["t_ms"]))} for e in rec[seg_id].get("events", [])]
            # Clamp an event marked after the last captured frame to the segment end.
            for e in events:
                e["t_ms"] = max(0, min(e["t_ms"], real_ms))
        assembled.append({
            "index": idx, "id": seg_id, "kind": item["kind"], "scene": scene,
            "label": item.get("label") or rec.get(seg_id, {}).get("banner", seg_id),
            "banner": rec.get(seg_id, {}).get("banner") if item["kind"] == "seg" else None,
            "start_ms": cursor_ms, "duration_ms": real_ms, "end_ms": cursor_ms + real_ms,
            "file": out_rel, "events": events,
            "frames": len(rec[seg_id]["frames"]) if item["kind"] == "seg" else 1,
            "mobile_framed": bool(rec.get(seg_id, {}).get("mobile")) if item["kind"] == "seg" else False,
        })
        segment_files.append((DEMO / out_rel).as_posix())
        cursor_ms += real_ms
    total_ms = cursor_ms

    # 3. Concatenate all segment files (stream copy, identical encode settings).
    concat_list = BUILD / "segments.ffconcat"
    concat_list.write_text("ffconcat version 1.0\n" + "\n".join(f"file '{Path(p).name}'" for p in segment_files) + "\n", encoding="utf-8")
    run_media("ffmpeg", ["-f", "concat", "-safe", "0", "-i", "build/segments.ffconcat", "-c", "copy", "build/clean_raw.mp4"], DEMO)

    # 4. Resolve subtitle cues against real segment/event timestamps.
    by_id = {seg["id"]: seg for seg in assembled}

    def resolve(seg_id: str, anchor: Any) -> int:
        seg = by_id[seg_id]
        if isinstance(anchor, str) and anchor not in ("start", "end"):
            events = {e["name"]: e["t_ms"] for e in seg["events"]}
            if anchor not in events:
                raise SystemExit(f"subtitle anchor {anchor!r} not recorded in {seg_id}: {sorted(events)}")
            offset = events[anchor]
        elif anchor in ("start", 0, 0.0):
            offset = 0
        elif anchor in ("end", 1, 1.0):
            offset = seg["duration_ms"]
        elif isinstance(anchor, (int, float)):
            offset = int(round(float(anchor) * seg["duration_ms"]))
        else:
            raise SystemExit(f"bad subtitle anchor {anchor!r}")
        return seg["start_ms"] + max(0, min(int(offset), seg["duration_ms"]))

    cues: list[dict[str, Any]] = []
    for i, (seg_id, start_anchor, end_anchor, raw_text) in enumerate(CUES):
        start = resolve(seg_id, start_anchor)
        end = resolve(seg_id, end_anchor)
        if end <= start:
            raise SystemExit(f"cue {i + 1} has non-positive duration: {seg_id} {start_anchor}->{end_anchor}")
        lines = textwrap.wrap(raw_text, width=60, break_long_words=False, break_on_hyphens=False)
        if len(lines) > 2:
            raise SystemExit(f"cue {i + 1} wraps to {len(lines)} lines (max 2): {raw_text!r}")
        cues.append({"index": i + 1, "seg": seg_id, "start_ms": start, "end_ms": end,
                     "text": raw_text, "lines": lines})
    cues.sort(key=lambda c: (c["start_ms"], c["index"]))
    # Validate: no overlap, minimum 1.2 s, readable speed. Extend short/overlapping
    # cues into available gaps rather than letting subtitles flash or collide.
    for i, cue in enumerate(cues):
        prev_end = cues[i - 1]["end_ms"] if i else 0
        nxt_start = cues[i + 1]["start_ms"] if i + 1 < len(cues) else total_ms
        if cue["start_ms"] < prev_end + 40:
            cue["start_ms"] = prev_end + 40
        max_end = nxt_start - 40
        min_end = cue["start_ms"] + int(max(1200, len(cue["text"]) / 18.0 * 1000))
        if cue["end_ms"] < min_end:
            cue["end_ms"] = min(min_end, max_end)
        if cue["end_ms"] <= cue["start_ms"] + 300:
            raise SystemExit(f"cue {cue['index']} cannot fit readable window: {cue['start_ms']}..{cue['end_ms']} {cue['text']!r}")
        cue["chars_per_s"] = round(len(cue["text"]) / ((cue["end_ms"] - cue["start_ms"]) / 1000.0), 1)
    max_cps = max(c["chars_per_s"] for c in cues)
    over = [c for c in cues if c["chars_per_s"] > 21.0 or len(c["lines"]) > 2]
    if over:
        raise SystemExit("subtitle readability validation failed (must be <=21 chars/s and <=2 lines): " + json.dumps([(c["index"], c["chars_per_s"], c["text"]) for c in over]))
    for c in cues:
        if c["chars_per_s"] > 19.5:
            print(f"NOTE subtitle cue {c['index']} {c['chars_per_s']} cps: {c['text']}", flush=True)

    srt_blocks = []
    for cue in cues:
        srt_blocks.append(f"{cue['index']}\n{srt_time(cue['start_ms'])} --> {srt_time(cue['end_ms'])}\n" + "\n".join(cue["lines"]) + "\n")
    SRT.write_text("\n".join(srt_blocks), encoding="utf-8")

    # 5. Final encodes.
    run_media("ffmpeg", ["-i", "build/clean_raw.mp4",
                         "-vf", f"fps={FPS},format=yuv420p", "-r", str(FPS),
                         "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                         "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
                         "-g", str(FPS * 2), "-movflags", "+faststart", "-an",
                         "vlm_annotate_full_demo_clean.mp4"], DEMO, timeout=1200)

    force_style = ("FontName=Arial,FontSize=14,PrimaryColour=&H00FFFFFF,"
                   "OutlineColour=&H00101417,BackColour=&H99000000,BorderStyle=1,Outline=1,Shadow=0,Bold=0,"
                   "MarginL=34,MarginR=34,MarginV=8,Alignment=2")
    # Compact translucent caption band at the bottom keeps captions crisp over both
    # light UI captures and dark designed cards without covering the main content.
    subtitle_band = "drawbox=x=0:y=626:w=iw:h=94:color=black@0.78:t=fill"
    vf_sub = f"fps={FPS},format=yuv420p,{subtitle_band},subtitles=vlm_annotate_full_demo.srt:force_style='{force_style}'"
    run_media("ffmpeg", ["-i", "build/clean_raw.mp4", "-vf", vf_sub, "-r", str(FPS),
                         "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                         "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
                         "-g", str(FPS * 2), "-movflags", "+faststart", "-an",
                         "vlm_annotate_full_demo_subtitled.mp4"], DEMO, timeout=1800)

    # WhatsApp-friendly: same 1280x720/30 fps, burned-in subtitles, capped bitrate.
    wa_vf = f"fps={FPS},format=yuv420p,{subtitle_band},subtitles=vlm_annotate_full_demo.srt:force_style='{force_style}'"
    run_media("ffmpeg", ["-i", "build/clean_raw.mp4", "-vf", wa_vf, "-r", str(FPS),
                         "-c:v", "libx264", "-preset", "slow", "-crf", "28",
                         "-maxrate", "430k", "-bufsize", "860k",
                         "-profile:v", "high", "-level", "4.0", "-pix_fmt", "yuv420p",
                         "-g", str(FPS * 3), "-movflags", "+faststart", "-an",
                         "vlm_annotate_full_demo_whatsapp.mp4"], DEMO, timeout=1800)

    infos = {name: probe(DEMO / f"vlm_annotate_full_demo_{name}.mp4") for name in ("clean", "subtitled", "whatsapp")}
    for name, info in infos.items():
        if info["codec"] != "h264" or info["pix_fmt"] != "yuv420p" or info["width"] != 1280 or info["height"] != 720:
            raise SystemExit(f"{name} failed codec/geometry validation: {info}")
        if abs(info["fps"] - 30.0) > 0.05:
            raise SystemExit(f"{name} is not 30 fps: {info['fps']}")
        if not (205.0 <= info["duration_s"] <= 340.0):
            raise SystemExit(f"{name} duration outside ~3.5-5.7 min: {info['duration_s']}")
    if infos["whatsapp"]["bytes"] > 15 * 1024 * 1024:
        raise SystemExit(f"WhatsApp export exceeds 15 MB: {infos['whatsapp']['mb']} MB — lower bitrate/CRF in build_demo_video.py")

    # 6. QA frames across all 7 scenes, taken from the subtitled film near a cue midpoint.
    picks: list[tuple[int, str]] = [
        (1, "title"), (2, "pipeline"), (2, "adapters"), (2, "new_search"),
        (3, "progress"), (3, "timings"), (4, "benchmarks_audit"), (4, "benchmarks_contract"),
        (5, "review"), (5, "stale_412"), (5, "bruno"), (5, "mobile"), (5, "inactivity"),
        (6, "export"), (6, "zip_evidence"), (7, "closing"),
    ]
    qa_index: list[dict[str, Any]] = []
    for n, (scene, tag) in enumerate(picks, start=1):
        seg = next(s for s in assembled if s["scene"] == scene and not (tag == "timings" and s["id"] != "card_03_timings"))
        if tag in ("timings", "zip_evidence", "closing", "pipeline", "adapters", "title"):
            # Prefer the matching card id for card-only labels.
            wanted = {"title": "card_00_title", "pipeline": "card_02_pipeline", "adapters": "card_02_adapters",
                      "timings": "card_03_timings", "zip_evidence": "card_06_zip", "closing": "card_07_closing"}.get(tag)
            if wanted:
                seg = by_id[wanted]
        elif tag == "export":
            seg = by_id["s6_export"]
        elif tag == "access":
            seg = by_id["s1_access"]
        elif tag == "new_search":
            seg = by_id["s2_new_search"]
        elif tag == "progress":
            seg = by_id["s3_progress"]
        elif tag == "benchmarks_audit":
            seg = by_id["s4_benchmarks"]
        elif tag == "benchmarks_contract":
            seg = by_id["s4_benchmarks"]
        elif tag in ("review", "stale_412", "bruno", "mobile", "inactivity"):
            seg = by_id[{"review": "s5a_review", "stale_412": "s5b_stale", "bruno": "s5c_bruno", "mobile": "s5d_mobile", "inactivity": "s5e_inactivity"}[tag]]
        # Pick a time inside the segment that has a subtitle cue when possible.
        seg_cues = [c for c in cues if c["seg"] == seg["id"]]
        if tag == "benchmarks_audit":
            ev = {e["name"]: e["t_ms"] for e in seg["events"]}
            seg_cues = [c for c in seg_cues if c["start_ms"] - seg["start_ms"] <= ev.get("model_audit", 99999)]
            if not seg_cues:
                seg_cues = cues
            c = seg_cues[-1] if seg_cues else None
        elif tag == "benchmarks_contract":
            ev = {e["name"]: e["t_ms"] for e in seg["events"]}
            local = [c for c in seg_cues if c["start_ms"] - seg["start_ms"] >= ev.get("contract", 0)]
            c = local[0] if local else (seg_cues[-1] if seg_cues else None)
        elif tag == "export":
            c = next((c for c in seg_cues if "label_polarity" in c["text"] or "worker" in c["text"]), seg_cues[0] if seg_cues else None)
        else:
            c = seg_cues[min(len(seg_cues) // 2, len(seg_cues) - 1)] if seg_cues else None
        if c is not None:
            at_ms = (c["start_ms"] + c["end_ms"]) // 2
        else:
            at_ms = seg["start_ms"] + max(600, seg["duration_ms"] // 2)
        at_ms = max(seg["start_ms"] + 300, min(at_ms, seg["end_ms"] - 300))
        out_name = f"{n:02d}_scene{scene}_{tag}.png"
        run_media("ffmpeg", ["-ss", f"{at_ms / 1000:.3f}", "-i", "vlm_annotate_full_demo_subtitled.mp4",
                             "-frames:v", "1", "-q:v", "2", f"qa_frames/{out_name}"], DEMO)
        qa_index.append({"file": f"qa_frames/{out_name}", "scene": scene, "tag": tag, "at_ms": at_ms,
                         "segment": seg["id"], "subtitle": c["text"] if c else None})

    # 7. Manifest + enriched timeline.
    scenes: dict[str, Any] = {}
    for scene in range(1, 8):
        items = [s for s in assembled if s["scene"] == scene]
        scenes[str(scene)] = {
            "title": SCENE_TITLES[scene],
            "start_ms": min(s["start_ms"] for s in items),
            "end_ms": max(s["end_ms"] for s in items),
            "duration_s": round((max(s["end_ms"] for s in items) - min(s["start_ms"] for s in items)) / 1000.0, 2),
            "segments": [s["id"] for s in items],
        }
    ai_scene_ids = {"card_02_pipeline", "card_02_adapters", "s2_new_search", "card_03_timings", "s4_benchmarks"}
    ai_ms = sum(s["duration_ms"] for s in assembled if s["id"] in ai_scene_ids)
    manifest = {
        "schema": "vlm-demo-video-manifest-v1",
        "built_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds"),
        "target": {"width": W, "height": H, "fps": FPS, "codec": "h264", "pix_fmt": "yuv420p"},
        "total_duration_s": round(total_ms / 1000.0, 2),
        "total_duration_ms": total_ms,
        "segments": assembled,
        "scenes": scenes,
        "ai_algorithm_focus": {
            "seconds": round(ai_ms / 1000.0, 1),
            "percent_of_runtime": round(ai_ms / total_ms * 100.0, 1),
            "included_segments": sorted(ai_scene_ids),
            "note": "Dedicated AI pipeline, adapter, Auto-Refine, real-model timing/benchmark and export-evidence segments; excludes title/access/review/export-UI interaction.",
        },
        "videos": infos,
        "subtitles": {
            "srt": "eval_results/demo_video/vlm_annotate_full_demo.srt",
            "cue_count": len(cues), "max_chars_per_s": max_cps,
            "max_lines": max(len(c["lines"]) for c in cues),
            "style": force_style,
            "cues": cues,
        },
        "qa_frames": qa_index,
        "regenerate": "node frontend/qa/record_demo_video.cjs && .venv\\Scripts\\python.exe scripts\\build_demo_video.py",
        "honesty": {
            "ui_detections": "explicit mock adapter (synthetic intervals, never real detection)",
            "auto_refine": "real cached Session-2 Gemini rewrite for demo_short (no live API call during recording)",
            "real_evidence": "Admin Benchmarks snapshot, timing card and export ZIP facts reuse Session-2 real GPU / live Gemini measurements",
            "not_executed": ["full 53-video GPU rerun", "long_20min", "long_30min"],
        },
    }
    (DEMO / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    enriched = dict(timeline)
    enriched["assembled"] = {
        "total_duration_ms": total_ms,
        "scenes": scenes,
        "segments": assembled,
        "ai_focus_percent": manifest["ai_algorithm_focus"]["percent_of_runtime"],
        "outputs": infos,
        "subtitles": {"srt": "eval_results/demo_video/vlm_annotate_full_demo.srt", "cue_count": len(cues), "max_cps": max_cps},
    }
    TIMELINE.write_text(json.dumps(enriched, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print("BUILD_OK")
    print(json.dumps({"total_s": manifest["total_duration_s"], "scenes": {k: v["duration_s"] for k, v in scenes.items()},
                      "ai_focus_pct": manifest["ai_algorithm_focus"]["percent_of_runtime"],
                      "cues": len(cues), "max_cps": max_cps, "max_lines": manifest["subtitles"]["max_lines"],
                      "videos": infos}, indent=2))


if __name__ == "__main__":
    main()
