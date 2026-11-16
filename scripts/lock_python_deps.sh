#!/usr/bin/env bash
# Regenerate, or check, the four hash-pinned Python locks in backend/ (docs/PYTHON_DEPENDENCY_LOCK.md).
#
#   scripts/lock_python_deps.sh           rewrite the four *.lock.txt files, keeping every existing pin
#   scripts/lock_python_deps.sh --check   re-resolve into a temporary directory and fail on any difference
#
# Both modes need network access to the package index. Existing pins are kept as resolver preferences,
# so nothing is upgraded unless an input file (requirements*.txt) changed. To upgrade on purpose, edit the input
# file, run this script, review the diff, and re-run the full verification (docs/PYTHON_DEPENDENCY_LOCK.md §5).
set -euo pipefail

UV_VERSION="0.11.32"   # the uv release these locks were generated and checked with
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
OPTS=(--universal --python-version 3.12 --generate-hashes --annotation-style line
      --custom-compile-command "scripts/lock_python_deps.sh" --quiet)

if ! command -v uv >/dev/null 2>&1; then
  echo "uv $UV_VERSION is required (pinned for reproducible output)" >&2; exit 2
fi
found="$(uv --version | awk '{print $2}')"
if [[ "$found" != "$UV_VERSION" ]]; then
  echo "uv $UV_VERSION is required, found $found: output formatting or resolution may differ" >&2; exit 2
fi

compile() {  # $1 = output directory
  local out="$1"
  (cd "$BACKEND" && uv pip compile requirements-dev.txt "${OPTS[@]}" -o "$out/requirements-dev.lock.txt")
  (cd "$BACKEND" && uv pip compile requirements.txt "${OPTS[@]}" --constraint requirements-dev.lock.txt \
      -o "$out/requirements.lock.txt")
  (cd "$BACKEND" && uv pip compile requirements-audit.txt "${OPTS[@]}" -o "$out/requirements-audit.lock.txt")
  (cd "$BACKEND" && uv pip compile requirements-bootstrap.txt "${OPTS[@]}" -o "$out/requirements-bootstrap.lock.txt")
}

if [[ "${1:-}" == "--check" ]]; then
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  cp "$BACKEND"/requirements-dev.lock.txt "$BACKEND"/requirements.lock.txt "$BACKEND"/requirements-audit.lock.txt \
     "$BACKEND"/requirements-bootstrap.lock.txt "$tmp/"
  compile "$tmp"
  status=0
  for f in requirements-dev.lock.txt requirements.lock.txt requirements-audit.lock.txt requirements-bootstrap.lock.txt; do
    if ! diff -u "$BACKEND/$f" "$tmp/$f"; then status=1; fi
  done
  if [[ $status -eq 0 ]]; then echo "locks reproduce: PASS"; else echo "locks differ from a fresh resolution: FAIL" >&2; fi
  exit $status
elif [[ $# -eq 0 ]]; then
  compile "$BACKEND"
  python3 "$ROOT/scripts/verify_python_env.py" check-locks
else
  echo "usage: $0 [--check]" >&2; exit 2
fi
