#!/usr/bin/env python3
"""Publish docs/wiki/*.md to the repository's GitHub Wiki (.wiki.git).

Note: GitHub creates `<repo>.wiki.git` after the first Wiki page has been
initialized once via the GitHub web UI (`/<owner>/<repo>/wiki/_new`).
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIKI_SRC = ROOT / "docs" / "wiki"
DEFAULT_REMOTE = "https://github.com/danielsolo707/OpenDL.wiki.git"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remote", default=DEFAULT_REMOTE, help="GitHub wiki git remote URL")
    parser.add_argument("--message", default="docs(wiki): sync OpenDL wiki pages", help="commit message")
    parser.add_argument("--dry-run", action="store_true", help="stage and show diff without pushing")
    args = parser.parse_args(argv)

    pages = sorted(WIKI_SRC.glob("*.md"))
    if not pages:
        print(f"error: no wiki markdown files found in {WIKI_SRC}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="opendl-wiki-") as td:
        clone = subprocess.run(
            ["git", "clone", args.remote, td],
            capture_output=True,
            text=True,
        )
        if clone.returncode != 0:
            print(clone.stderr.strip(), file=sys.stderr)
            print(
                "\nHint: GitHub requires initializing the Wiki once in the browser "
                "(open https://github.com/danielsolo707/OpenDL/wiki and click 'Create the first page' -> Save), "
                "then re-run `python scripts/publish_wiki.py`.",
                file=sys.stderr,
            )
            return 1

        dst = Path(td)
        for src in pages:
            shutil.copy2(src, dst / src.name)

        subprocess.run(["git", "-C", td, "add", "-A"], check=True)
        diff = subprocess.run(["git", "-C", td, "status", "--short"], capture_output=True, text=True, check=True)
        if not diff.stdout.strip():
            print("Wiki is already up to date.")
            return 0
        print(diff.stdout.strip())
        if args.dry_run:
            print("Dry run complete (not pushed).")
            return 0
        subprocess.run(["git", "-C", td, "commit", "-m", args.message], check=True)
        subprocess.run(["git", "-C", td, "push", "origin", "HEAD"], check=True)
        print(f"Published {len(pages)} wiki pages to {args.remote}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
