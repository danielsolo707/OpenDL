#!/usr/bin/env bash
# Orchestrate OpenDL tests on a fresh Colab VM via the `colab` CLI.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SESSION="opendl-test"
TARBALL="${TMPDIR:-/tmp}/DanielEmpire.tar.gz"

command -v colab >/dev/null || { echo "colab CLI not found"; exit 1; }

# package (exclude vcs/caches/dbs/downloads)
tar --exclude=.git --exclude='__pycache__' --exclude='*.pyc' --exclude='*.db' \
    --exclude='opendl.token' --exclude='*.egg-info' \
    -czf "$TARBALL" -C "$(dirname "$ROOT")" "$(basename "$ROOT")"

cleanup() { colab stop -s "$SESSION" >/dev/null 2>&1 || true; }
trap cleanup EXIT

colab stop -s "$SESSION" >/dev/null 2>&1 || true
colab new -s "$SESSION" || exit 1
colab ssh -s "$SESSION" -- mkdir -p /content/work || true
colab upload -s "$SESSION" "$TARBALL" /content/work/DanielEmpire.tar.gz
colab ssh -s "$SESSION" -- bash -c '
  set -e
  cd /content/work
  tar -xzf DanielEmpire.tar.gz
  cd DanielEmpire
  pip install -q -e ".[mcp]" 2>/dev/null || pip install -q -e ".[mcp]" --break-system-packages || pip install -q -e . 2>/dev/null || true
  pip install -q fastmcp rich yt-dlp 2>/dev/null || true
  pip install -q aria2 2>/dev/null || true
  apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq aria2 >/dev/null 2>&1 || true
  python scripts/colab_test.py
'
