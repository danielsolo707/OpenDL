#!/usr/bin/env python3
"""Build portable one-file OpenDL binaries with PyInstaller.

This is intended for release CI and maintainers. End users should normally
install the `opendl-cli` wheel or download the release zip for their platform.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "opendl" / "web" / "static"
ENTRYPOINTS = {
    "opendl": ROOT / "scripts" / "entry_opendl.py",
    "opendl-mcp": ROOT / "scripts" / "entry_opendl_mcp.py",
}


def _platform_slug() -> str:
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    machine = (platform.machine() or "x64").lower()
    if machine in ("amd64", "x86_64"):
        machine = "x64"
    elif machine in ("arm64", "aarch64"):
        machine = "arm64"
    return f"{system}-{machine}"


def _binary_name(name: str) -> str:
    return f"{name}.exe" if os.name == "nt" else name


def _build_one(name: str, entry: Path, out_dir: Path) -> Path:
    work_dir = out_dir / "_build" / name
    spec_dir = out_dir / "_build" / "spec"
    dist_dir = out_dir / "_build" / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    spec_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        name,
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--paths",
        str(ROOT),
        "--add-data",
        f"{STATIC_DIR}{os.pathsep}opendl/web/static",
        "--hidden-import",
        "opendl.web.dashboard",
    ]
    # Bundle optional deps per binary so `opendl` doesn't bloat with `fastmcp`
    # and `opendl-mcp` doesn't bloat with `rich`.
    per_binary_collect = {
        "opendl": ("rich", "yt_dlp"),
        "opendl-mcp": ("fastmcp",),
    }
    for module in per_binary_collect.get(name, ()):
        if importlib.util.find_spec(module) is not None:
            cmd.extend(["--collect-all", module])
    if importlib.util.find_spec("tzdata") is not None:
        cmd.extend(["--collect-data", "tzdata"])
    cmd.append(str(entry))
    print("Running:", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=str(ROOT))
    built = dist_dir / _binary_name(name)
    if not built.is_file():
        raise FileNotFoundError(f"PyInstaller did not produce {built}")
    target = out_dir / _binary_name(name)
    if target.exists():
        target.unlink()
    shutil.copy2(built, target)
    if os.name != "nt":
        target.chmod(target.stat().st_mode | 0o755)
    # Smoke check the standalone binary.
    if name == "opendl":
        proc = subprocess.run([str(target), "--version"], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0 or "opendl" not in (proc.stdout or "").lower():
            raise RuntimeError(f"built binary failed smoke check: {proc.returncode} {proc.stdout!r} {proc.stderr!r}")
    elif name == "opendl-mcp":
        proc = subprocess.run([str(target), "--help"], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0 or "opendl" not in (proc.stdout or "").lower():
            raise RuntimeError(f"built binary failed smoke check: {proc.returncode} {proc.stdout!r} {proc.stderr!r}")
    return target


def build_binaries(out_dir: str | Path | None = None, *, archive: bool = False) -> dict:
    if importlib.util.find_spec("PyInstaller") is None:
        raise RuntimeError("PyInstaller is not installed. Install it with: pip install pyinstaller")
    out = Path(out_dir).resolve() if out_dir else ROOT / "dist" / "portable"
    out.mkdir(parents=True, exist_ok=True)
    built: list[Path] = []
    for name, entry in ENTRYPOINTS.items():
        if not entry.is_file():
            raise FileNotFoundError(f"entrypoint missing: {entry}")
        built.append(_build_one(name, entry, out))
    result = {"out_dir": str(out), "binaries": [str(p) for p in built]}
    if archive:
        slug = _platform_slug()
        readme = out / "PORTABLE-README.txt"
        launcher_lines = [
            "OpenDL portable binaries",
            "",
            "No Python installation is required.",
            "",
            "Start the local web dashboard:",
        ]
        if os.name == "nt":
            bat = out / "OpenDL-Web.bat"
            bat.write_text(
                "@echo off\r\n"
                "cd /d \"%~dp0\"\r\n"
                "echo Starting OpenDL web dashboard... Keep this window open. Press Ctrl+C to stop.\r\n"
                "\"%~dp0opendl.exe\" web\r\n"
                "pause\r\n",
                encoding="utf-8",
            )
            launcher_lines.append("  Double-click OpenDL-Web.bat")
            launcher_lines.append("  (or open a terminal and run: .\\opendl.exe web)")
        else:
            sh = out / "opendl-web.sh"
            sh.write_text(
                "#!/usr/bin/env sh\n"
                "cd \"$(dirname \"$0\")\"\n"
                "exec ./opendl web \"$@\"\n",
                encoding="utf-8",
            )
            sh.chmod(sh.stat().st_mode | 0o755)
            launcher_lines.append("  Run ./opendl-web.sh (or ./opendl web)")
        launcher_lines.extend([
            "",
            "Other commands:",
            "  opendl doctor          Check your environment",
            "  opendl token           Show the persistent daemon token",
            "  opendl --help          All CLI options",
            "",
            "Downloads are saved to your Downloads folder by default. State (database/token)",
            "is kept in your per-user OpenDL state directory, not in the download folder.",
            "",
        ])
        readme.write_text("\n".join(launcher_lines), encoding="utf-8")
        zip_path = out / f"opendl-portable-{slug}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in [*built, readme]:
                zf.write(item, arcname=item.name)
            for extra in ("OpenDL-Web.bat", "opendl-web.sh"):
                p = out / extra
                if p.is_file():
                    zf.write(p, arcname=p.name)
        result["zip"] = str(zip_path)
        result["platform"] = slug
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=None, help="directory for built binaries (default: dist/portable)")
    parser.add_argument("--zip", action="store_true", help="also create a platform zip with launcher/readme")
    args = parser.parse_args(argv)
    result = build_binaries(args.out_dir, archive=args.zip)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
