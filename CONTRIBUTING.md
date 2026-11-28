# Contributing to OpenDL

Thank you for helping improve **OpenDL**!

## Development Setup

```bash
git clone https://github.com/danielsolo707/OpenDL.git
cd OpenDL
pip install -e ".[all,dev]"
```

## Running Tests

```bash
python -m unittest discover -v
# or
python -m pytest -q
```

All tests use a local Range-capable HTTP server and temporary SQLite databases — no internet access is required.

## Guidelines

1. **Zero required runtime dependencies in core**: keep `opendl/core/` and `opendl/cli.py` pure Python 3.10+ stdlib; place optional integrations behind extras (`[tui]`, `[mcp]`, `[ytdlp]`, `[all]`).
2. **Test every change**: add or update tests in `tests/` and verify the full test suite passes cleanly before opening a PR.
3. **No secrets**: never commit tokens, credentials, local `.db` databases, or downloaded files.
4. **Clean code & safe defaults**: validate untrusted URLs/paths, preserve cross-platform support (Linux/macOS/Windows), and keep modules inside their dedicated subpackages (`core/`, `engine/`, `tui/`, `web/`, `mcp/`, `extras/`).

## Remote / Colab Verification

```bash
bash scripts/run_colab_tests.sh
```
