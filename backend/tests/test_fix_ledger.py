"""Tests for tools/check_fix_ledger.py.

The checker is a standalone stdlib script, so these tests drive it as a
subprocess (no app imports, no new dependencies) against fixture ledgers
under ``tmp_path``, plus the committed ``docs/fix-ledger.yaml`` when it is
present. Deleting the ledger is the documented undo of the fix-loop feature,
so the committed-ledger tests skip rather than fail when it is absent.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER = REPO_ROOT / "tools" / "check_fix_ledger.py"
LEDGER = REPO_ROOT / "docs" / "fix-ledger.yaml"

LEDGER_UNDO_SKIP = ("docs/fix-ledger.yaml is absent: deleting the ledger is "
                    "the documented undo of the fix-loop feature, so the "
                    "check must stay green afterwards")


def run_checker(path=None, cwd=None):
    cmd = [sys.executable, str(CHECKER)]
    if path is not None:
        cmd.append(str(path))
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                          cwd=cwd)


def write_ledger(tmp_path, body):
    path = tmp_path / "fix-ledger.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def entry_block(*, idea="123", pr="456",
                fingerprint="backend/app/ha.py|duplicate 30-day literal",
                attempts="1", status="open", last_failure="null",
                extra_lines=()):
    """One ledger entry in the documented shape (dash + aligned keys)."""
    lines = [f"  - idea: {idea}"]
    lines += [f"    {k}: {v}"
              for k, v in (("pr", pr), ("fingerprint", fingerprint),
                           ("attempts", attempts), ("status", status),
                           ("last_failure", last_failure))]
    lines += list(extra_lines)
    return "\n".join(lines) + "\n"


def ledger(blocks=(), fixes_line="fixes:"):
    return "schema_version: 1\n" + fixes_line + "\n" + "".join(blocks)


def test_committed_ledger_passes():
    if not LEDGER.exists():
        pytest.skip(LEDGER_UNDO_SKIP)
    result = run_checker(LEDGER)
    assert result.returncode == 0, result.stdout + result.stderr


def test_default_path_resolves_from_script_location(tmp_path):
    """No path argument: the checker must find the repo ledger via __file__,
    regardless of the working directory it was invoked from."""
    if not LEDGER.exists():
        pytest.skip(LEDGER_UNDO_SKIP)
    result = run_checker(cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_valid_multi_entry_ledger(tmp_path):
    body = ledger([
        entry_block(idea=123, pr=456),
        entry_block(idea=200, pr=101,
                    fingerprint="backend/app/x.py|stale literal",
                    attempts="2", status="merged"),
        entry_block(idea=201, pr=102, attempts="2", status="stalled",
                    last_failure="'2 attempts died: no owner response'"),
        entry_block(idea=202, pr=103,
                    fingerprint='"it''s|literal quoted text"'),
    ])
    result = run_checker(write_ledger(tmp_path, body))
    assert result.returncode == 0, result.stdout + result.stderr


def test_duplicate_idea_pr_key_fails(tmp_path):
    body = ledger([
        entry_block(idea=27, pr=105),
        entry_block(idea=27, pr=105,
                    fingerprint="other/path.py|same fix key again"),
    ])
    result = run_checker(write_ledger(tmp_path, body))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "duplicate" in output.lower()
    assert "27" in output and "105" in output


@pytest.mark.parametrize("last_failure", ["null", "''", '""'])
def test_stalled_without_reason_fails(tmp_path, last_failure):
    body = ledger([entry_block(attempts="2", status="stalled",
                               last_failure=last_failure)])
    result = run_checker(write_ledger(tmp_path, body))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "last_failure" in output


@pytest.mark.parametrize("overrides,needle", [
    ({"status": "'in-progress'"}, "status"),      # status outside the enum
    ({"attempts": "0"}, "attempts"),              # attempts < 1
    ({"attempts": "'two'"}, "attempts"),          # non-integer attempts
    ({"idea": "'not-an-id'"}, "idea"),            # non-integer idea
    ({"fingerprint": "''"}, "fingerprint"),       # empty fingerprint
])
def test_schema_violations_fail(tmp_path, overrides, needle):
    result = run_checker(write_ledger(tmp_path, ledger([entry_block(**overrides)])))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert needle in output


def test_missing_required_key_fails(tmp_path):
    body = ledger([entry_block()]).replace("    status: open\n", "")
    result = run_checker(write_ledger(tmp_path, body))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "status" in output  # the missing key is named


def test_unknown_key_fails(tmp_path):
    body = ledger([entry_block(extra_lines=["    notes: not in the schema"])])
    result = run_checker(write_ledger(tmp_path, body))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "unknown" in output.lower()


def test_nested_list_under_entry_key_fails(tmp_path):
    body = ledger([entry_block(extra_lines=["    meta:",
                                            "      - one",
                                            "      - two"])])
    result = run_checker(write_ledger(tmp_path, body))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "nesting" in output.lower()


@pytest.mark.parametrize("value", ["{path: claim}", "[1, 2]"])
def test_flow_syntax_fails(tmp_path, value):
    result = run_checker(write_ledger(tmp_path,
                                      ledger([entry_block(fingerprint=value)])))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "flow" in output.lower()


def test_block_scalar_fails(tmp_path):
    body = ledger([entry_block(last_failure="|",
                               extra_lines=["      attempt died twice"])])
    result = run_checker(write_ledger(tmp_path, body))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "block scalar" in output.lower()


def test_anchor_or_alias_fails(tmp_path):
    result = run_checker(write_ledger(
        tmp_path, ledger([entry_block(fingerprint="&fp backend/app/x.py|claim")])))
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "anchor" in output.lower()


def test_missing_ledger_file_exits_zero(tmp_path):
    result = run_checker(tmp_path / "absent.yaml")
    assert result.returncode == 0
    assert "no fix ledger" in result.stdout


@pytest.mark.parametrize("fixes_line", ["fixes: []", "fixes:"])
def test_empty_fixes_list_passes(tmp_path, fixes_line):
    result = run_checker(write_ledger(tmp_path,
                                      "schema_version: 1\n" + fixes_line + "\n"))
    assert result.returncode == 0, result.stdout + result.stderr