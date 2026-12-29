"""The full-run entry point: a bare `pytest` from the repo root must collect the
backend suite instead of stopping in collection before a single test.

Regression for the pre-merge run that named no failing test:

    $ cd <repo root> && python -m pytest -q
    ERROR backend/tests - ModuleNotFoundError: No module named 'app'
    no tests collected, 2 errors                              (exit 2)

`backend/pytest.ini`'s `pythonpath = .` / `testpaths = tests` only apply when
pytest starts in `backend/`. The repo-root `pytest.ini` restates the same two
settings against the real paths, and this test runs that exact command from the
root the way a fresh clone, a nightly or the merge gate does.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# `cd backend && python -m pytest --collect-only -q` at 41c7ab85 (this branch's
# base): the whole backend suite. The root invocation must not collect less.
BASELINE_COLLECTED = 2397


def test_bare_pytest_at_repo_root_collects_the_backend_suite():
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output[-3000:]
    match = re.search(r"(\d+) tests? collected", output)
    assert match, output[-3000:]
    assert int(match.group(1)) >= BASELINE_COLLECTED, output[-3000:]
