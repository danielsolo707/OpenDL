#!/usr/bin/env sh
# Install OpenDL for the current user. Review before running.
set -eu
PYTHON="${PYTHON:-python3}"
"$PYTHON" -m pip install --user --upgrade opendl
"$PYTHON" -m opendl doctor || true
echo "OpenDL installed. Try: opendl web"
