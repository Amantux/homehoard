#!/bin/sh
# Regenerate backend/requirements.lock (hash-locked) from backend/requirements.txt.
#
# The lock must be resolved by the SAME Python the image runs, so this uses a
# throwaway container of the Dockerfile's own base image. Run it after editing
# backend/requirements.txt (including after a Dependabot bump) and commit both.
#   scripts/relock.sh   (then commit backend/requirements.lock)
# pip-tools 7.5.3 is incompatible with pip >= 26.2 (missing allow_editables), so
# pip is pinned for the resolve only; the image itself keeps its own pip.
set -eu
cd "$(dirname "$0")/.."
IMG=$(sed -n 's/^FROM \(python:[^ ]*\)$/\1/p' Dockerfile | head -1)
[ -n "$IMG" ] || { echo "could not read the python base image from Dockerfile" >&2; exit 1; }
docker run --rm -v "$PWD/backend:/w" -w /w "$IMG" sh -c '
  python -m pip install -q --root-user-action=ignore "pip==26.1.1" "pip-tools==7.5.3" &&
  pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras \
    --no-emit-index-url --output-file=requirements.lock requirements.txt'
echo "wrote backend/requirements.lock for $IMG"
