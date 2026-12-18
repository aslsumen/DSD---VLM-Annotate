#!/usr/bin/env python
"""Thin wrapper so the KPI benchmark can also be launched from video_grounding/.

The single implementation lives in repository ``scripts/benchmark_kpis.py`` (stdlib only).
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "benchmark_kpis.py"
if not SCRIPT.is_file():  # installed wheel outside the monorepo
    raise SystemExit(f"benchmark_kpis.py not found at {SCRIPT}")
sys.argv[0] = str(SCRIPT)
runpy.run_path(str(SCRIPT), run_name="__main__")
