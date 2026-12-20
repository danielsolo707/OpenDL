#!/usr/bin/env sh
# Install OpenDL for the current user on Linux/macOS. Review before running.
set -eu

FULL=0
for arg in "$@"; do
  case "$arg" in
    --help|-h)
      echo "Usage: install.sh [--full]"
      echo "Installs OpenDL (opendl-cli) with pipx when available, otherwise into a private venv."
      echo "  --full    Install opendl-cli[all] (Rich TUI + MCP server + yt-dlp)"
      exit 0
      ;;
    --full)
      FULL=1
      ;;
    *)
      echo "Unknown option: $arg (try --help)" >&2
      exit 2
      ;;
  esac
done

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Error: Python 3.10+ was not found on PATH. Install Python 3.10+ or download the portable zip from GitHub Releases." >&2
  exit 1
fi

VER_OK="$("$PYTHON" -c 'import sys; print(1 if sys.version_info >= (3, 10) else 0)')"
if [ "$VER_OK" != "1" ]; then
  VER_STR="$("$PYTHON" --version 2>&1 || true)"
  echo "Error: OpenDL requires Python 3.10 or newer (found: $VER_STR)." >&2
  exit 1
fi

if [ "$FULL" = "1" ]; then
  PKG_SPEC="opendl-cli[all]"
else
  PKG_SPEC="opendl-cli"
fi

if command -v pipx >/dev/null 2>&1; then
  pipx install --force "$PKG_SPEC"
else
  VENV="${OPENDL_INSTALL_VENV:-$HOME/.local/share/opendl-venv}"
  BIN_DIR="${OPENDL_INSTALL_BIN:-$HOME/.local/bin}"
  "$PYTHON" -m venv "$VENV"
  "$VENV/bin/python" -m pip install --upgrade pip "$PKG_SPEC"
  mkdir -p "$BIN_DIR"
  ln -sf "$VENV/bin/opendl" "$BIN_DIR/opendl"
  ln -sf "$VENV/bin/opendl-mcp" "$BIN_DIR/opendl-mcp"
  echo "Installed $PKG_SPEC into $VENV; ensure $BIN_DIR is on PATH."
fi

if command -v opendl >/dev/null 2>&1; then
  opendl setup || true
  opendl doctor || true
elif [ -n "${BIN_DIR:-}" ] && [ -x "$BIN_DIR/opendl" ]; then
  "$BIN_DIR/opendl" setup || true
  "$BIN_DIR/opendl" doctor || true
fi
echo "OpenDL installed & browser auto-wake configured! Try: opendl web"
