"""PyInstaller entrypoint for the portable OpenDL CLI/daemon binary."""
from opendl.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
