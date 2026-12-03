#!/bin/bash
# Downstream replacement for the pinned builder's `git am --3way` patch steps.
#
# The media workflow restores src_packages from a cache, and the x86_64 and
# aarch64 build trees share it. A cached source tree can therefore already
# carry a patch commit while the build tree's patch stamp is missing, and
# re-running `git am` then fails ("could not build fake ancestor"). Apply each
# patch only when it is absent; accept it when it is already present; fail
# loudly when it is neither, so a drifted upstream is never silently built.
set -euo pipefail

git am --abort >/dev/null 2>&1 || true

for patch in "$@"; do
  name=$(basename "$patch")
  if git apply --check "$patch" 2>/dev/null; then
    git am --no-3way "$patch"
  elif git apply --reverse --check "$patch" 2>/dev/null; then
    echo "Patch already present in cached source: $name"
  else
    echo "Patch $name neither applies nor is already present in $(pwd)" >&2
    git apply --check -v "$patch" >&2 || true
    exit 1
  fi
done
