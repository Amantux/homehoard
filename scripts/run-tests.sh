#!/usr/bin/env bash
# One full-test command for this repo: two Python suites, two environments.
#
#   scripts/run-tests.sh            both suites (default)
#   scripts/run-tests.sh backend    backend suite only   (CI job: backend-tests)
#   scripts/run-tests.sh ha         HA suite only        (CI job: integration-tests)
#
# The suites never share an interpreter. `backend/` holds the backend suite
# (backend/pytest.ini owns it: rootdir backend/, testpaths tests) with deps from
# backend/requirements.txt. The Home Assistant integration suite under
# custom_components/homehoard/tests needs the harness from
# custom_components/homehoard/tests/requirements_test.txt, which forbids being
# installed into the backend interpreter, so it gets its own venv and runs from
# the repo root.
#
# Each venv is created on first use and reused while its requirements file and
# interpreter are unchanged (.venv-backend/, .venv-ha/; both git-ignored).
# Overrides: BACKEND_PYTHON (default python3), HA_PYTHON (default: newest of
# python3.14/3.13/3.12/python3), HA_REQUIREMENTS (default requirements_test.txt;
# CI's minimum-HA leg passes requirements_test_min.txt as $2).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
BACKEND_VENV="$ROOT/.venv-backend"
HA_VENV="$ROOT/.venv-ha"
BACKEND_REQUIREMENTS="$ROOT/backend/requirements.txt"

# Scratch space for both suites (pytest's tmp_path files, pip's build dirs),
# inside the repo and git-ignored. The suites write hundreds of MB there (media
# uploads), so relying on the host's /tmp — a small tmpfs on some hosts — makes
# the run fail with ENOSPC halfway through. pytest is given an explicit
# --basetemp per suite, which it clears at the start of each run, so repeated
# runs do not accumulate.
TMP_ROOT="$ROOT/.test-tmp"
mkdir -p "$TMP_ROOT"
export TMPDIR="$TMP_ROOT"
export PIP_NO_CACHE_DIR=1   # no growing wheel cache; the venvs are the cache
HA_REQUIREMENTS="${2:-custom_components/homehoard/tests/requirements_test.txt}"
case "$HA_REQUIREMENTS" in /*) ;; *) HA_REQUIREMENTS="$ROOT/$HA_REQUIREMENTS" ;; esac

usage() {
  cat <<'EOF'
Usage: scripts/run-tests.sh [backend|ha|all]

  backend   the backend suite: cd backend && python3 -m pytest -q
  ha        the Home Assistant integration suite, in its own venv (newest
            Python available; set HA_PYTHON to pin one)
  all       both suites, each in its own environment (default)

Env: BACKEND_PYTHON, HA_PYTHON, HA_REQUIREMENTS — see the header of this file.
EOF
}

# venv_for <venv dir> <interpreter> <requirements file> [extra requirement...]
# Reuse the venv when it was built from this interpreter and this requirements
# file; otherwise rebuild it. A failing install is a failure of the run.
venv_for() {
  local venv=$1 py=$2 req=$3 want
  shift 3
  want=$( { "$py" -V 2>&1; cat "$req"; printf '%s\n' "$@"; } | sha256sum | cut -d' ' -f1 )
  if [ -x "$venv/bin/python" ] && [ "$(cat "$venv/.requirements.sha256" 2>/dev/null)" = "$want" ]; then
    echo "   env: reusing $venv ($("$py" -V 2>&1), requirements unchanged)"
    return 0
  fi
  echo "   env: building $venv from $("$py" -V 2>&1) and ${req#"$ROOT"/}"
  rm -rf "$venv"
  "$py" -m venv "$venv"
  if ! "$venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$req" "$@"; then
    echo "   ERROR: could not install ${req#"$ROOT"/} with $("$py" -V 2>&1)." >&2
    echo "   This suite is NOT skipped: the run fails." >&2
    return 1
  fi
  printf '%s\n' "$want" > "$venv/.requirements.sha256"
}

# run <label> <working dir> <command...>
# Streams the suite's output, then repeats its pytest summary line under the
# suite's name, so both suites' results are visible in one run's log.
run() {
  local label=$1 dir=$2; shift 2
  local log rc=0 summary
  log=$(mktemp)
  if ! ( cd "$dir" && "$@" ) 2>&1 | tee "$log"; then rc=1; fi
  summary=$(grep -E ' in [0-9]+\.[0-9]+s' "$log" | tail -1 || true)
  echo "== $label: ${summary:-no pytest summary line (pytest exited non-zero)}"
  rm -f "$log"
  return $rc
}

run_backend() {
  local py=${BACKEND_PYTHON:-python3}
  echo "== backend suite: backend/ (pytest.ini, requirements.txt) with $py"
  command -v "$py" >/dev/null || { echo "   ERROR: '$py' not found (set BACKEND_PYTHON)" >&2; return 1; }
  venv_for "$BACKEND_VENV" "$py" "$BACKEND_REQUIREMENTS" pytest || return 1
  run backend "$ROOT/backend" "$BACKEND_VENV/bin/python" -m pytest -q \
    --basetemp="$TMP_ROOT/pytest-backend"
}

run_ha() {
  local py=${HA_PYTHON:-} c
  if [ -z "$py" ]; then
    for c in python3.14 python3.13 python3.12 python3; do
      if command -v "$c" >/dev/null 2>&1; then py=$c; break; fi
    done
  fi
  [ -n "$py" ] || { echo "   ERROR: no Python found for the HA harness (set HA_PYTHON)" >&2; return 1; }
  echo "== home assistant suite: ${HA_REQUIREMENTS#"$ROOT"/} with $py, own venv"
  venv_for "$HA_VENV" "$py" "$HA_REQUIREMENTS" || return 1
  # -o asyncio_mode=auto: the async tests carry no per-test marker.
  run "home assistant" "$ROOT" "$HA_VENV/bin/python" -m pytest \
    custom_components/homehoard/tests -q -o asyncio_mode=auto \
    --basetemp="$TMP_ROOT/pytest-ha"
}

status=0
case "${1:-all}" in
  backend) run_backend || status=1 ;;
  ha)      run_ha      || status=1 ;;
  all)     run_backend || status=1
           run_ha      || status=1 ;;
  -h|--help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac
[ "$status" -eq 0 ] || echo "FAILED: at least one suite did not pass" >&2
exit "$status"
