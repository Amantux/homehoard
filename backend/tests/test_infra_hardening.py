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


def _security_scan() -> str:
    return (ROOT / ".github/workflows/security-scan.yml").read_text()


def test_scanners_are_pinned_by_version_and_sha256():
    # HH-08: no `main`-branch install script piped into sh, no unpinned tools.
    wf = _security_scan()
    assert "trivy/main/contrib/install.sh" not in wf
    assert not re.search(r"curl[^\n]*\|\s*sh", wf)
    for var in ("TRIVY_SHA256", "GITLEAKS_SHA256"):
        assert re.search(var + r": [0-9a-f]{64}\b", wf), var
        assert f"${{{var}}}  " in wf  # actually verified with sha256sum -c
    assert wf.count("sha256sum -c -") >= 2
    assert re.search(r'pip-audit==\d+\.\d+', wf)


def test_scheduled_runs_fail_when_a_scanner_could_not_run():
    wf = _security_scan()
    # Each downloader branches on the schedule event and exits non-zero.
    assert wf.count('"$GITHUB_EVENT_NAME" = "schedule"') >= 2
    assert "continue-on-error: ${{ github.event_name != 'schedule' }}" in wf
