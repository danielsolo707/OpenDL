#!/usr/bin/env sh
# Install OpenDL for the current user. Review before running.
set -eu
if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
  echo "Usage: install.sh"
  echo "Installs OpenDL with pipx when available, otherwise into a private venv."
  exit 0
fi
PYTHON="${PYTHON:-python3}"
if command -v pipx >/dev/null 2>&1; then
  pipx install --force opendl-cli
else
  VENV="${OPENDL_INSTALL_VENV:-$HOME/.local/share/opendl-venv}"
  BIN_DIR="${OPENDL_INSTALL_BIN:-$HOME/.local/bin}"
  "$PYTHON" -m venv "$VENV"
  "$VENV/bin/python" -m pip install --upgrade pip opendl-cli
  mkdir -p "$BIN_DIR"
  ln -sf "$VENV/bin/opendl" "$BIN_DIR/opendl"
  ln -sf "$VENV/bin/opendl-mcp" "$BIN_DIR/opendl-mcp"
  echo "Installed into $VENV; ensure $BIN_DIR is on PATH."
fi
if command -v opendl >/dev/null 2>&1; then
  opendl doctor || true
elif [ -n "${BIN_DIR:-}" ] && [ -x "$BIN_DIR/opendl" ]; then
  "$BIN_DIR/opendl" doctor || true
fi
echo "OpenDL installed. Try: opendl web"
