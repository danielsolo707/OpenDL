#!/usr/bin/env bash
# Orchestrate OpenDL tests on a fresh Colab VM via the `colab` CLI.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR_NAME="$(basename "$ROOT")"
SESSION="opendl-test"
TARBALL="${TMPDIR:-/tmp}/${DIR_NAME}.tar.gz"

command -v colab >/dev/null || { echo "colab CLI not found"; exit 1; }

# package (exclude vcs/caches/dbs/tokens/venvs/downloads)
tar --exclude=.git --exclude='.venv' --exclude='venv' --exclude='.pytest_cache' \
    --exclude='__pycache__' --exclude='*.pyc' --exclude='*.db' --exclude='*.db-wal' \
    --exclude='*.db-shm' --exclude='*.token' --exclude='*.key' --exclude='*.worker.lock' \
    --exclude='*.daemon.json' --exclude='tui_prefs.json' --exclude='*.egg-info' \
    --exclude='dist' --exclude='build' \
    -czf "$TARBALL" -C "$(dirname "$ROOT")" "$DIR_NAME"

cleanup() { colab stop -s "$SESSION" >/dev/null 2>&1 || true; }
trap cleanup EXIT

colab stop -s "$SESSION" >/dev/null 2>&1 || true
colab new -s "$SESSION" || exit 1
colab ssh -s "$SESSION" -- mkdir -p /content/work || true
colab upload -s "$SESSION" "$TARBALL" "/content/work/${DIR_NAME}.tar.gz"
colab ssh -s "$SESSION" -- bash -c "
  set -e
  cd /content/work
  tar -xzf '${DIR_NAME}.tar.gz'
  cd '${DIR_NAME}'
  pip install -q -e '.[dev]' 2>/dev/null || pip install -q -e '.[dev]' --break-system-packages || pip install -q -e . 2>/dev/null || true
  pip install -q fastmcp rich yt-dlp 2>/dev/null || true
  apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq aria2 >/dev/null 2>&1 || true
  python scripts/colab_test.py
"
