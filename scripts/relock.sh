#!/bin/sh
# Compile backend/requirements.txt (hash-locked, installed) from backend/requirements.in.
#
# The lock must be resolved by the SAME Python the image runs, so this uses a
# throwaway container of the Dockerfile's own base image. Run it after editing
# backend/requirements.in by hand, and commit both. Dependabot recompiles the
# pair itself, so its PRs do not need this.
# pip-tools 7.5.3 is incompatible with pip >= 26.2 (missing allow_editables), so
# pip is pinned for the resolve only; the image itself keeps its own pip.
set -eu
cd "$(dirname "$0")/.."
IMG=$(sed -n 's/^FROM \(python:[^ ]*\)$/\1/p' Dockerfile | head -1)
[ -n "$IMG" ] || { echo "could not read the python base image from Dockerfile" >&2; exit 1; }
docker run --rm -v "$PWD/backend:/w" -w /w "$IMG" sh -c '
  python -m pip install -q --root-user-action=ignore "pip==26.1.1" "pip-tools==7.5.3" &&
  pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras \
    --no-emit-index-url --output-file=requirements.txt requirements.in'
echo "wrote backend/requirements.txt for $IMG"
