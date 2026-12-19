# Using OpenDL with AI agents (MCP)

Install the MCP extra from a source checkout (OpenDL is not on PyPI yet) and start the server:

```bash
git clone https://github.com/danielsolo707/OpenDL.git
cd OpenDL
python -m pip install -e ".[mcp]"
opendl-mcp --help
```

Once `opendl-cli` is published to PyPI, `pipx install "opendl-cli[mcp]"` will work instead.

Example agent task: "Find the official Hugging Face download URLs for these three models, queue them in OpenDL, and report progress until all finish or fail."

Safety defaults:

- Internal HTTP backend only unless external backends are explicitly allowed.
- Redacted job DTOs: no raw metadata, credential-bearing URLs, or full local paths.
- Hard caps for connections, retries, concurrency, bytes, and free disk.
- Persisted origin policy so later CLI/daemon runs cannot widen MCP permissions.
- SSRF protections for private, loopback, link-local, and metadata addresses, with redirect re-validation.

Treat any agent with download access as able to consume disk and bandwidth. Set allowed roots and caps before connecting an untrusted agent.
