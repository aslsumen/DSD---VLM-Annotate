"""Parsing smoke CLI options should require only the standard library."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "smoke_e2e.py"


@pytest.mark.parametrize(
    ("option", "code"),
    [("--help", 0), ("--unknown", 2), ("--s", 2), ("--save", 2), ("--save-evid", 2)],
)
def test_argument_parsing_does_not_create_workspace(tmp_path, option, code):
    env = dict(os.environ, TMPDIR=str(tmp_path), TMP=str(tmp_path), TEMP=str(tmp_path))
    result = subprocess.run(
        [sys.executable, "-S", str(SCRIPT), option], env=env, capture_output=True, text=True
    )
    assert result.returncode == code, result.stderr
    assert not list(tmp_path.glob("vlm-annotate-smoke-*"))
