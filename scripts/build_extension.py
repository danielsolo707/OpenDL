#!/usr/bin/env python3
"""Build installable Chrome and Firefox MV3 extension packages from extension/."""
from __future__ import annotations

import argparse
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "extension"
ASSETS = (
    "shared.js",
    "background.js",
    "content_pair.js",
    "overlay_dialog.js",
    "style.css",
    "popup.html",
    "popup.js",
    "options.html",
    "options.js",
    "confirm.html",
    "confirm.js",
    "icons/icon-16.png",
    "icons/icon-48.png",
    "icons/icon-128.png",
)
MANIFESTS = {
    "chrome": "manifest.chrome.json",
    "firefox": "manifest.firefox.json",
}
REQUIRED_HOST_PERMISSIONS = {
    "http://127.0.0.1/*",
    "http://localhost/*",
    "http://[::1]/*",
    "http://*/*",
    "https://*/*",
}


def validate_manifest(browser: str, manifest: dict) -> None:
    if manifest.get("manifest_version") != 3:
        raise ValueError(f"{browser}: manifest_version must be 3")
    perms = set(manifest.get("permissions") or [])
    for needed in ("contextMenus", "storage", "activeTab", "downloads", "alarms", "notifications", "nativeMessaging", "scripting"):
        if needed not in perms:
            raise ValueError(f"{browser}: missing permission {needed!r}")
    hosts = set(manifest.get("host_permissions") or [])
    missing = REQUIRED_HOST_PERMISSIONS - hosts
    if missing:
        raise ValueError(f"{browser}: missing required host_permissions: {sorted(missing)}")
    extra = hosts - REQUIRED_HOST_PERMISSIONS
    if extra:
        raise ValueError(f"{browser}: unexpected host_permissions: {sorted(extra)}")
    for cs in manifest.get("content_scripts") or []:
        matches = set(cs.get("matches") or [])
        scripts = list(cs.get("js") or [])
        if scripts == ["content_pair.js"]:
            if not matches or any(
                not m.startswith(("http://127.0.0.1/", "http://localhost/", "http://[::1]/"))
                for m in matches
            ):
                raise ValueError(f"{browser}: content_pair.js matches must be loopback-only")
        elif scripts == ["overlay_dialog.js"]:
            if matches != {"http://*/*", "https://*/*"} or cs.get("all_frames") is not False:
                raise ValueError(f"{browser}: overlay_dialog.js must match http(s) top frames only")
        else:
            raise ValueError(f"{browser}: unexpected content_scripts entry: {scripts!r}")
    bg = manifest.get("background") or {}
    if browser == "chrome":
        if not manifest.get("key"):
            raise ValueError("chrome: manifest must include a fixed public 'key' for deterministic Extension ID")
        if bg.get("service_worker") != "background.js":
            raise ValueError("chrome: background.service_worker must be background.js")
        if "scripts" in bg:
            raise ValueError("chrome: background.scripts is invalid for Chrome MV3")
        if "browser_specific_settings" in manifest:
            raise ValueError("chrome: browser_specific_settings is Firefox-only")
    elif browser == "firefox":
        if bg.get("scripts") != ["shared.js", "background.js"]:
            raise ValueError("firefox: background.scripts must list shared.js and background.js")
        if "service_worker" in bg:
            raise ValueError("firefox: background.service_worker is not supported by Firefox MV3")
        gecko = (manifest.get("browser_specific_settings") or {}).get("gecko") or {}
        if not gecko.get("id"):
            raise ValueError("firefox: browser_specific_settings.gecko.id is required")
    else:
        raise ValueError(f"unknown browser {browser!r}")
    if manifest.get("action", {}).get("default_popup") != "popup.html":
        raise ValueError(f"{browser}: action.default_popup must be popup.html")
    if manifest.get("options_page") != "options.html":
        raise ValueError(f"{browser}: options_page must be options.html")
    icons = manifest.get("icons") or {}
    for size in ("16", "48", "128"):
        icon_rel = icons.get(size)
        if not icon_rel or not (SOURCE / icon_rel).is_file():
            raise ValueError(f"{browser}: missing icon for size {size}: {icon_rel!r}")


def build_extension(out_dir: str | Path | None = None) -> dict[str, dict[str, str]]:
    out = Path(out_dir).resolve() if out_dir else ROOT / "dist" / "extension"
    out.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict[str, str]] = {}
    for browser, manifest_name in MANIFESTS.items():
        manifest_src = SOURCE / manifest_name
        manifest = json.loads(manifest_src.read_text(encoding="utf-8"))
        validate_manifest(browser, manifest)
        stage = out / f"extension-{browser}"
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(parents=True)
        (stage / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        for asset in ASSETS:
            src = SOURCE / asset
            if not src.is_file():
                raise FileNotFoundError(f"extension asset missing: {src}")
            dst = stage / asset
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        zip_path = out / f"opendl-extension-{browser}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(p for p in stage.rglob("*") if p.is_file()):
                zf.write(item, arcname=item.relative_to(stage).as_posix())
        results[browser] = {"dir": str(stage), "zip": str(zip_path)}
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=None, help="output directory for staged dirs and zips")
    args = parser.parse_args(argv)
    results = build_extension(args.out_dir)
    for browser, paths in results.items():
        print(f"{browser}: {paths['dir']} -> {paths['zip']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
