"""Static guards for the build/release files (HH-06, HH-08, HH-20, HH-03...).

These read the repo's own Dockerfile and workflows, so a later edit that quietly
undoes a hardening step fails here instead of in production.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _dockerfile() -> str:
    return (ROOT / "Dockerfile").read_text()


def test_app_dir_is_not_chowned_to_the_app_user():
    # HH-06: the entrypoint and backup_hook.py run as root; /app must stay
    # root-owned so the unprivileged server user cannot rewrite them.
    for line in _dockerfile().splitlines():
        if "chown" in line and not line.lstrip().startswith("#"):
            assert not re.search(r"chown\s+(-\w+\s+)*\S+\s+(.*\s)?/app(\s|$|/)", line), line
    assert "chown -R app:app /data" in _dockerfile()


def test_no_runtime_bytecode_writes_under_app():
    assert "PYTHONDONTWRITEBYTECODE=1" in _dockerfile()
