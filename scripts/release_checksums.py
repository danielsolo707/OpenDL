#!/usr/bin/env python3
"""Generate or verify SHA-256 checksums for release artifacts."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opendl.core.updates import verify_checksums, write_checksums


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("files", nargs="+")
    gen.add_argument("-o", "--output", default="SHA256SUMS")
    ver = sub.add_parser("verify")
    ver.add_argument("checksum_file")
    ver.add_argument("--directory")
    args = parser.parse_args()
    if args.command == "generate":
        print(write_checksums(args.files, args.output))
        return 0
    result = verify_checksums(args.checksum_file, args.directory)
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
