# Using OpenDL with AI agents (MCP)

Install the MCP extra and start the server:

```bash
python -m pip install "opendl-cli[mcp]"
opendl-mcp --help
```

If you use `pipx`: `pipx install "opendl-cli[mcp]"`.

Example agent task: "Find the official Hugging Face download URLs for these three models, queue them in OpenDL, and report progress until all finish or fail."

Safety defaults:

- Internal HTTP backend only unless external backends are explicitly allowed.
- Redacted job DTOs: no raw metadata, credential-bearing URLs, or full local paths.
- Hard caps for connections, retries, concurrency, bytes, and free disk.
- Persisted origin policy so later CLI/daemon runs cannot widen MCP permissions.
- SSRF protections for private, loopback, link-local, and metadata addresses, with redirect re-validation.

Treat any agent with download access as able to consume disk and bandwidth. Set allowed roots and caps before connecting an untrusted agent.
