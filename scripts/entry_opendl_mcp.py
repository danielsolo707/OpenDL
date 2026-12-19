"""PyInstaller entrypoint for the portable OpenDL MCP server binary."""
from opendl.mcp.server import main

if __name__ == "__main__":
    raise SystemExit(main())
