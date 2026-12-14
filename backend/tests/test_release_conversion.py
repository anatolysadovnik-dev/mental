"""Конвертер RELEASE → YAML v2 (#35): воспроизводимость и сверка с источником."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
RELEASES = BACKEND.parent / "materials" / "releases" / "2026-11-23"

pytestmark = pytest.mark.skipif(not RELEASES.exists(), reason="нет materials/releases")


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", *args], cwd=BACKEND, capture_output=True,
                          text=True, timeout=300)


def test_repo_yaml_is_reproducible_from_release_markdown():
    r = _run("scripts.convert_release", "--check")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_conversion_adds_no_words_not_in_source():
    r = _run("scripts.verify_release")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
