"""Optional yt-dlp backend for video/audio sites."""
from __future__ import annotations

import os
import queue
import re
import shlex
import shutil
import subprocess
import threading
import time

from ..core.errors import DownloadError
from ..core.fsutil import remove_file_quiet, write_secret_temp_file
from ..core.net import is_loopback_url, resolve_proxy_for
from ..core.probe import _origin_of, _strip_sensitive_headers, probe
from ..core.transfer import make_transfer_snapshot


def _kill_proc_tree(proc: subprocess.Popen) -> None:
    """Terminate yt-dlp AND any child ffmpeg/aria2 subprocesses cleanly on Windows & POSIX."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                check=False,
            )
            proc.wait(timeout=3)
            return
        except Exception:
            pass
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass

_SIZE_UNITS = {
    "B": 1, "KIB": 1024, "MIB": 1024 ** 2, "GIB": 1024 ** 3, "TIB": 1024 ** 4,
    "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3, "TB": 1000 ** 4,
}


def _size(text: str, unit: str) -> int:
    try:
        return int(float(text) * _SIZE_UNITS.get((unit or "B").upper(), 1))
    except (TypeError, ValueError):
        return 0


def _parse_progress(line: str):
    """Parse a yt-dlp `[download]` line into (downloaded, total|0)."""
    m = re.search(r"\[download\]\s+([\d.]+)%\s+of\s+~?\s*([\d.]+)\s*([KMGTP]?i?B)", line, re.I)
    if m:
        pct = float(m.group(1))
        total = _size(m.group(2), m.group(3))
        return int(total * pct / 100.0), total
    m = re.search(r"\[download\]\s+([\d.]+)\s*([KMGTP]?i?B)\s+of\s+~?\s*([\d.]+)\s*([KMGTP]?i?B)", line, re.I)
    if m:
        return _size(m.group(1), m.group(2)), _size(m.group(3), m.group(4))
    return None


class YtDlpEngine:
    name = "ytdlp"

    def __init__(self, binary: str = "yt-dlp"):
        self.binary = shutil.which(binary) or shutil.which("youtube-dl") or binary

    def download(self, url, dest, *, connections=4, speed_limit=0, retries=3, headers=None,
                 progress=None, stop_event=None, pause_event=None, checksum_type="sha256",
                 checksum=None, timeout=30, redirect_guard=None, domain_limiter=None,
                 auth=None, limiter=None, proxy_mode="system", proxy_url=None,
                 on_telemetry=None) -> str:
        if not shutil.which(self.binary):
            raise DownloadError("yt-dlp not found; pip install yt-dlp or use backend=http")
        base_headers = dict(headers or {})
        initial_url = url
        if redirect_guard is not None and url.lower().startswith(("http://", "https://")):
            info = probe(url, headers=base_headers, timeout=min(timeout, 15),
                         redirect_guard=redirect_guard, auth=auth,
                         proxy_mode=proxy_mode, proxy_url=proxy_url)
            if info.blocked_redirect:
                raise DownloadError(f"blocked redirect: {info.blocked_redirect}")
            if info.final_url:
                url = info.final_url

        eff_base = _strip_sensitive_headers(base_headers) if _origin_of(url) != _origin_of(initial_url) else base_headers
        if auth is not None and hasattr(auth, "headers_for"):
            headers = auth.headers_for(url, eff_base)
        else:
            headers = eff_base

        dest_abs = os.path.abspath(dest)
        out_dir = os.path.dirname(dest_abs) or "."
        os.makedirs(out_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(dest_abs))[0] or "download"
        outtmpl = os.path.join(out_dir, stem + ".%(ext)s")
        started = time.time()
        if "\r" in url or "\n" in url:
            raise DownloadError("invalid URL containing newline")
        conf_lines: list[str] = []
        args = [
            self.binary, "--ignore-config", "--no-playlist", "--newline", "--continue", "--no-mtime",
            "-o", outtmpl,
            "--retries", str(max(0, int(retries))),
            "--fragment-retries", str(max(0, int(retries))),
        ]
        if is_loopback_url(url):
            args += ["--proxy", ""]
        else:
            explicit_px = auth.proxy_for(url) if (auth is not None and hasattr(auth, "proxy_for")) else None
            px = resolve_proxy_for(url, explicit_proxy=explicit_px, proxy_mode=proxy_mode, proxy_url=proxy_url)
            if px:
                if "\r" in px or "\n" in px:
                    raise DownloadError("invalid proxy URL containing newline")
                conf_lines.append(f"--proxy {shlex.quote(px)}")
            elif (proxy_mode or "system").lower() == "direct":
                args += ["--proxy", ""]
        if speed_limit:
            args += ["--limit-rate", str(int(speed_limit))]
        for k, v in (headers or {}).items():
            hdr_line = f"{k}: {v}"
            if "\r" in hdr_line or "\n" in hdr_line:
                raise DownloadError("invalid header containing newline")
            conf_lines.append(f"--add-header {shlex.quote(hdr_line)}")

        conf_path = None
        batch_path = None
        try:
            if conf_lines:
                conf_path = write_secret_temp_file(
                    "\n".join(conf_lines) + "\n", prefix="opendl-ytdlp-", suffix=".conf"
                )
                args += ["--config-locations", conf_path]
            batch_path = write_secret_temp_file(url + "\n", prefix="opendl-ytdlp-url-", suffix=".txt")
            args += ["--batch-file", batch_path]

            while True:
                if stop_event is not None and stop_event.is_set():
                    raise DownloadError("canceled")
                if pause_event is not None:
                    while pause_event.is_set():
                        time.sleep(0.1)
                        if stop_event is not None and stop_event.is_set():
                            raise DownloadError("canceled")

                proc = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                lines_q: queue.Queue = queue.Queue()
                eof_marker = object()

                def _reader(_p=proc, _q=lines_q, _eof=eof_marker):
                    try:
                        if _p.stdout:
                            for ln in _p.stdout:
                                _q.put(ln)
                    finally:
                        _q.put(_eof)

                rt = threading.Thread(target=_reader, daemon=True)
                rt.start()
                paused = False
                recent_lines: list[str] = []
                try:
                    while True:
                        if stop_event is not None and stop_event.is_set():
                            _kill_proc_tree(proc)
                            raise DownloadError("canceled")
                        if pause_event is not None and pause_event.is_set():
                            _kill_proc_tree(proc)
                            paused = True
                            break
                        try:
                            item = lines_q.get(timeout=0.1)
                        except queue.Empty:
                            if proc.poll() is not None and not rt.is_alive():
                                break
                            continue
                        if item is eof_marker:
                            break
                        recent_lines.append(str(item).strip())
                        recent_lines = recent_lines[-5:]
                        parsed = _parse_progress(item)
                        if parsed:
                            if progress:
                                progress(parsed[0], parsed[1])
                            if on_telemetry is not None:
                                try:
                                    p_done, p_tot = parsed
                                    on_telemetry(make_transfer_snapshot(
                                        mode="external",
                                        total=p_tot,
                                        downloaded=p_done,
                                        allocated_bytes=p_done,
                                        max_connections=1,
                                        active_connections=1,
                                        supports_ranges=True,
                                        spans=[[0, p_done, max(0, p_tot - 1) if p_tot else -1, "downloading"]],
                                        connections=[{
                                            "id": 1,
                                            "state": "downloading",
                                            "start": 0,
                                            "end": max(0, p_tot - 1) if p_tot else -1,
                                            "downloaded": p_done,
                                            "total": p_tot,
                                            "speed": 0.0,
                                            "host": "yt-dlp",
                                            "retries": 0,
                                            "note": "Managed by yt-dlp",
                                        }],
                                        state_note="Managed by yt-dlp",
                                    ))
                                except Exception:
                                    pass
                    rc = proc.wait(timeout=10)
                finally:
                    if proc.poll() is None:
                        _kill_proc_tree(proc)
                    if proc.stdout:
                        try:
                            proc.stdout.close()
                        except Exception:
                            pass
                if paused:
                    continue
                if rc != 0:
                    detail = " | ".join(line for line in recent_lines if line)[-500:]
                    raise DownloadError(f"yt-dlp exited {rc}" + (f": {detail}" if detail else ""))
                break
        finally:
            remove_file_quiet(conf_path)
            remove_file_quiet(batch_path)

        if os.path.exists(dest_abs):
            return dest_abs
        candidates = []
        for name in os.listdir(out_dir):
            if name.endswith((".part", ".ytdl")):
                continue
            p = os.path.join(out_dir, name)
            if not os.path.isfile(p):
                continue
            if not (name == stem or name.startswith(stem + ".")):
                continue
            if os.path.getmtime(p) + 1 < started:
                continue
            candidates.append(p)
        if candidates:
            return max(candidates, key=os.path.getmtime)
        raise DownloadError("yt-dlp produced no matching output file")
