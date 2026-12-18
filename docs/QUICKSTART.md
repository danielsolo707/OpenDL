# OpenDL quickstart

## Install

```bash
python -m pip install opendl
opendl doctor
```

For the full TUI and MCP server:

```bash
python -m pip install "opendl[tui,mcp]"
```

From a source checkout:

```bash
python -m pip install -e ".[all,dev]"
python -m unittest discover -s tests -t .
```

## First download

```bash
opendl add https://example.com/file.zip
opendl ls
opendl web
```

Open the dashboard URL printed by `opendl web`. Run `opendl doctor` whenever setup, backend, token, disk, or permission problems appear.

## Updates

```bash
opendl update
```

OpenDL never silently installs updates. Verify release SHA-256 checksums before upgrading.
