#!/usr/bin/env python3
"""Capture live high-DPI screenshots of the OpenDL Sea Glass Web Dashboard.

Usage (requires local Chrome/Chromium or Playwright):
    python scripts/capture_screenshots.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from opendl.core import DownloadManager
from opendl.core.model import Job, Queue, Schedule, Status
from opendl.web.daemon import _ReuseThreadingHTTPServer, _make_handler


def _find_browser() -> str | None:
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome", "msedge"):
        hit = shutil.which(name)
        if hit:
            return hit
    if os.name == "nt":
        candidates = [
            os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Microsoft", "Edge", "Application", "msedge.exe"),
        ]
        for c in candidates:
            if c and os.path.isfile(c):
                return c
    return None


def main() -> int:
    browser = _find_browser()
    if not browser:
        print("Chrome/Chromium/Edge not found on PATH or standard install locations.")
        return 1
    tmp = tempfile.mkdtemp(prefix="opendl-shots-")
    dl_dir = os.path.join(tmp, "dl")
    profile_dir = os.path.join(tmp, "profile")
    os.makedirs(dl_dir, exist_ok=True)
    os.makedirs(profile_dir, exist_ok=True)
    mgr = DownloadManager(download_dir=dl_dir, db_path=os.path.join(tmp, "opendl.db"))
    mgr.add_queue(Queue(name="ai-models", concurrency=2, priority=5))
    mgr.add_schedule(Schedule(target="default", kind="daily", at="02:00", queue="default"))

    MB, GB = 1024 * 1024, 1024 * 1024 * 1024
    now = time.time()
    for j in [
        Job(url="https://huggingface.co/Qwen/Qwen2.5-Coder-32B-Instruct-GGUF/resolve/main/qwen-2.5-coder-32b-q4_k_m.gguf",
            filename="qwen-2.5-coder-32b-q4_k_m.gguf", queue="ai-models", status=Status.ACTIVE,
            total=int(4.8 * GB), downloaded=int(3.2 * GB), speed=24.5 * MB, connections=8,
            created=now - 5, meta={"origin": "mcp", "actor": "claude-mcp"}),
        Job(url="https://releases.ubuntu.com/24.04/ubuntu-24.04.2-desktop-amd64.iso",
            filename="ubuntu-24.04.2-desktop-amd64.iso", queue="default", status=Status.ACTIVE,
            total=int(5.9 * GB), downloaded=int(2.1 * GB), speed=15.2 * MB, connections=8, created=now - 10),
        Job(url="https://cdn.opendl.dev/assets/sea-glass-tokens-v3.zip",
            filename="sea-glass-tokens-v3.zip", queue="default", status=Status.COMPLETED,
            total=int(42.6 * MB), downloaded=int(42.6 * MB), speed=0, connections=4,
            created=now - 20, meta={"origin": "mcp", "actor": "opendl-mcp"}),
    ]:
        mgr.store.upsert_job(j)

    tok = "screenshot-demo-token"
    base_handler = _make_handler(mgr, tok)
    login_cookie_holder: list[str] = []

    class _ScreenshotHandler(base_handler):  # type: ignore[misc, valid-type]
        def do_GET(self):
            if self.path == "/__screenshot_login":
                cookie = login_cookie_holder[0] if login_cookie_holder else ""
                self.send_response(302)
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.send_header("Location", "/")
                self.end_headers()
                return
            super().do_GET()

    httpd = _ReuseThreadingHTTPServer(("127.0.0.1", 0), _ScreenshotHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    # Exchange token via POST /api/auth/login for an HttpOnly session cookie (no ?token= query auth).
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/auth/login",
        data=json.dumps({"token": tok}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-OpenDL-CSRF": "1",
            "Origin": f"http://127.0.0.1:{port}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        set_cookie = resp.headers.get("Set-Cookie") or ""
        if set_cookie:
            login_cookie_holder.append(set_cookie)

    out_dir = os.path.abspath(os.path.join("docs", "screenshots"))
    os.makedirs(out_dir, exist_ok=True)
    out_png = os.path.join(out_dir, "webui-downloads-dark.png")
    try:
        subprocess.run([
            browser, "--headless=new", "--disable-gpu",
            "--no-first-run", "--no-default-browser-check",
            f"--user-data-dir={profile_dir}", "--window-size=1280,800",
            "--virtual-time-budget=2500",
            f"--screenshot={out_png}", f"http://127.0.0.1:{port}/__screenshot_login",
        ], check=True)
        if not os.path.isfile(out_png) or os.path.getsize(out_png) == 0:
            raise RuntimeError(f"Browser exited 0 but did not write screenshot: {out_png}")
        print("Saved:", out_png)
    finally:
        httpd.shutdown()
        httpd.server_close()
        mgr.stop()
        mgr.store.close()
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
