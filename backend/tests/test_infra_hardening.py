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


def test_pip_audit_audits_the_lock_and_scheduled_runs_fail_when_it_cannot_complete():
    wf = _security_scan()
    job = wf[wf.index("  python-deps:"): wf.index("  npm-deps:")]
    # The shipped pins (hash-locked file), not the re-resolved requirements.txt.
    assert "pip-audit -r backend/requirements.lock --require-hashes" in job
    assert "pip-audit -r backend/requirements.txt" not in job
    assert 'python-version: "3.14"' in job  # same Python as the image
    # Findings stay advisory; a report-less (incomplete) run fails on schedule.
    assert "-f json -o pip-audit.json" in job
    verify = job[job.index("Verify the audit completed"):]
    assert "json.load(open(\"pip-audit.json\"))" in verify
    assert "if: always() && steps.install.outcome == 'success'" in verify
    assert "continue-on-error: ${{ github.event_name != 'schedule' }}" in verify
    audit = job[job.index("name: pip-audit\n"): job.index("Verify the audit completed")]
    assert "continue-on-error: true" in audit


def test_relock_script_reads_the_image_tag_from_the_dockerfile():
    script = (ROOT / "scripts/relock.sh").read_text()
    assert "pip-compile" in script and "--generate-hashes" in script
    assert "Dockerfile" in script and "docker run" in script


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _lock_entries() -> dict[str, tuple[str, int]]:
    """{normalised name: (version, number of hashes)} from requirements.lock."""
    out: dict[str, tuple[str, int]] = {}
    text = (ROOT / "backend/requirements.lock").read_text()
    for block in re.split(r"\n(?=[A-Za-z0-9][A-Za-z0-9._-]*==)", text):
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", block)
        if m:
            out[_norm(m.group(1))] = (m.group(2), len(re.findall(r"--hash=sha256:[0-9a-f]{64}", block)))
    return out


def test_image_installs_only_hash_locked_requirements():
    # HH-20
    df = _dockerfile()
    assert "pip install --no-cache-dir --require-hashes -r backend/requirements.lock" in df
    assert "-r backend/requirements.txt" not in df


def test_lock_matches_requirements_txt_and_every_entry_has_hashes():
    # A Dependabot bump of requirements.txt must be followed by `scripts/relock.sh`;
    # this fails until it is, so the image never silently keeps the old pin.
    lock = _lock_entries()
    assert len(lock) > 40
    for name, (_ver, n) in lock.items():
        assert n >= 1, f"{name} has no hashes"
    for line in (ROOT / "backend/requirements.txt").read_text().splitlines():
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==([^\s#]+)", line)
        if m:
            assert lock.get(_norm(m.group(1)), (None,))[0] == m.group(3), (
                f"requirements.lock is stale for {m.group(1)}: run scripts/relock.sh and commit backend/requirements.lock"
            )


def test_binary_packages_carry_hashes_for_both_architectures():
    # Wheels for amd64 and aarch64 are separate files with separate hashes; a
    # lock resolved for one arch only would break the other's image build.
    lock = _lock_entries()
    for pkg in ("psycopg-binary", "bcrypt", "pillow", "pydantic-core"):
        assert lock[pkg][1] >= 4, (pkg, lock[pkg])


def test_provenance_attestation_is_pinned_and_least_privilege():
    wf = (ROOT / ".github/workflows/ci.yml").read_text()
    assert re.search(r"actions/attest-build-provenance@[0-9a-f]{40} # v\d", wf)
    job = wf[wf.index("  merge-manifest:"):wf.index("  release:")]
    assert "id-token: write" in job and "attestations: write" in job
    head = wf[:wf.index("\njobs:")]
    assert "id-token" not in head and "attestations" not in head  # never workflow-wide


def test_ci_python_installs_are_pinned():
    wf = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "--upgrade pip" not in wf
    assert not re.search(r"pip install (pytest|pyyaml)\b(?!==)", wf)
    assert "pip install pyyaml\n" not in wf


def test_addon_does_not_map_share_and_documents_manager_role():
    # HH-21: nothing uses /share, so the add-on must not request it.
    # Read as text: PyYAML is not in backend/requirements.txt, so CI's backend
    # job does not have it (same reason test_config_contract hand-parses).
    cfg = (ROOT / "homehoard/config.yaml").read_text()
    assert not re.search(r"^map:", cfg, re.M)
    assert not re.search(r"^\s*-\s*share(:|\s|$)", cfg, re.M)
    # still required by use_shared_postgres
    assert re.search(r"^hassio_role:\s*manager\s*$", cfg, re.M)
    assert "python:3.11" not in (ROOT / "homehoard/apparmor.txt").read_text()


def test_compose_leaves_registration_to_close_itself():
    # HH-13: unset = open only until the first account exists (api/users.py).
    compose = (ROOT / "docker-compose.yml").read_text()
    assert 'HBOX_ALLOW_REGISTRATION: "${HBOX_ALLOW_REGISTRATION:-}"' in compose
    assert 'HBOX_ALLOW_REGISTRATION: "true"' not in compose


def test_dockerignore_excludes_env_files():
    lines = {ln.strip() for ln in (ROOT / ".dockerignore").read_text().splitlines()}
    assert {".env", ".env.*"} <= lines


def test_ha_validate_workflow_is_read_only_at_workflow_level():
    wf = (ROOT / ".github/workflows/ha-validate.yml").read_text()
    top = wf.split("\njobs:")[0]
    assert re.search(r"^permissions:\n  contents: read\n", top, re.M)


def _relock_wf() -> str:
    return (ROOT / ".github/workflows/relock-dependabot.yml").read_text()


def test_every_workflow_action_is_pinned_to_a_commit_sha_with_a_version_comment():
    for wf in sorted((ROOT / ".github/workflows").glob("*.yml")):
        for line in wf.read_text().splitlines():
            m = re.search(r"\buses:\s*(\S+)", line)
            if m and not m.group(1).startswith("./"):
                assert re.search(r"@[0-9a-f]{40}\s+# ", line), f"{wf.name}: {line.strip()}"


def _relock_run_lines(wf: str) -> list[str]:
    """Every command line of every `run:` body (single- and multi-line), in order."""
    out: list[str] = []
    src = wf.splitlines()
    i = 0
    while i < len(src):
        m = re.match(r"^(\s+)run:\s*(.*)$", src[i])
        i += 1
        if not m:
            continue
        indent, rest = len(m.group(1)), m.group(2).strip()
        if rest and rest not in ("|", ">", "|-", ">-"):
            out.append(rest)
            continue
        while i < len(src) and (not src[i].strip() or len(src[i]) - len(src[i].lstrip()) > indent):
            if src[i].strip() and not src[i].strip().startswith("#"):
                out.append(src[i].strip())
            i += 1
    return out


def test_relock_workflow_is_dependabot_only_and_least_privilege():
    wf = _relock_wf()
    # Runs the base branch's copy with a write token, so the trigger and the
    # actor gate are the whole security boundary.
    assert re.search(r"^on:\n  pull_request_target:", wf, re.M)
    assert "pull_request:" not in wf.split("\njobs:")[0].replace("pull_request_target:", "")
    cond = wf[wf.index("    if: >"):wf.index("    permissions:")]
    assert "user.login == 'dependabot[bot]'" in cond
    assert "github.actor == 'dependabot[bot]'" in cond
    assert "head.repo.full_name == github.repository" in cond
    # No token by default; contents: write only on the one job.
    head = wf.split("\njobs:")[0]
    assert re.search(r"^permissions: \{\}$", head, re.M)
    assert not re.search(r"^\s*[\w-]+: write", head, re.M)
    assert wf.count("contents: write") == 1
    assert not re.search(r"^\s*(packages|id-token|actions|pull-requests): write", wf, re.M)
    assert re.search(r"cancel-in-progress: \$\{\{ github\.event_name == 'pull_request_target' \}\}", wf)


def test_relock_workflow_never_runs_code_from_the_pr_branch():
    wf = _relock_wf()
    # The only checkout is of the BASE sha, with no persisted credentials.
    assert wf.count("actions/checkout@") == 1
    assert "ref: ${{ github.event.pull_request.base.sha }}" in wf
    assert "persist-credentials: false" in wf
    # The PR head is never the checkout ref, and the only thing run from the
    # workspace is the base copy of scripts/relock.sh.
    assert "ref: ${{ github.event.pull_request.head" not in wf
    lines = _relock_run_lines(wf)
    # Before the head checkout only scripts/relock.sh (base copy) may be run.
    head_i = next(i for i, ln in enumerate(lines) if re.search(r"git checkout\b.*\$HEAD_SHA", ln))
    interp = re.compile(r"^(?:sh|bash|python3?|node|make|pip3?|source|\.|\./\S*|\S+\.(?:sh|py))\b|^(?:sh|bash|python3?)\s")
    execs_before = [ln for ln in lines[:head_i] if interp.match(ln)]
    assert execs_before == ["sh scripts/relock.sh"], execs_before
    # After the PR tree is checked out nothing may execute from it: only
    # git plumbing and trivial shell. This covers the multi-line push step.
    allowed = ("cp ", "git ", "echo ", "exit ", "fi", "if ", "set ", "auth=", "printf ",
               "-c ", "-m ", "commit ", "push ", "backend/")
    for ln in lines[head_i + 1:]:
        assert ln.startswith(allowed) and not interp.match(ln), f"runs code after the PR checkout: {ln}"
    # The requirements file is vetted as data before it reaches pip-compile:
    # the head-commit file-set refusal and the option/URL grep, by exact text.
    joined = "\n".join(lines)
    assert r"grep -vxE 'backend/requirements\.(txt|lock)'" in joined
    assert 'git diff --name-only "$HEAD_SHA~1" "$HEAD_SHA"' in joined
    assert r"grep -nE '^[[:space:]]*-|://|[[:space:]]@[[:space:]]' " in joined
    assert "not relocking" in joined and joined.count("exit 1") >= 2
    # No force push.
    assert "--force" not in wf and "push -f" not in wf


def test_changelog_gate_exempts_the_lock_like_requirements_txt():
    wf = (ROOT / ".github/workflows/ci.yml").read_text()
    assert r"requirements[^/]*\.(txt|lock)" in wf
