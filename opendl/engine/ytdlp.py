"""Optional yt-dlp backend for video/audio sites."""
from __future__ import annotations

import os
import shutil
import subprocess

from .http import DownloadError


class YtDlpEngine:
    name = "ytdlp"

    def __init__(self, binary: str = "yt-dlp"):
        self.binary = shutil.which(binary) or shutil.which("youtube-dl") or binary

    def download(self, url, dest, *, connections=4, speed_limit=0, retries=3, headers=None,
                 progress=None, stop_event=None, pause_event=None, checksum_type="sha256",
                 checksum=None, timeout=30) -> str:
        if not shutil.which(self.binary):
            raise DownloadError("yt-dlp not found; pip install yt-dlp or use backend=http")
        out_dir = os.path.dirname(os.path.abspath(dest)) or "."
        os.makedirs(out_dir, exist_ok=True)
        # output template; let yt-dlp pick final extension
        stem = os.path.splitext(os.path.basename(dest))[0] or "%(title)s"
        outtmpl = os.path.join(out_dir, stem + ".%(ext)s")
        args = [self.binary, "--no-playlist", "--newline", "-o", outtmpl,
                "--retries", str(retries), "--fragment-retries", str(retries)]
        if speed_limit:
            args += ["--limit-rate", str(int(speed_limit))]
        args.append(url)
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            for line in proc.stdout or []:
                if stop_event is not None and stop_event.is_set():
                    proc.terminate()
                    raise DownloadError("canceled")
            rc = proc.wait()
            if rc != 0:
                raise DownloadError(f"yt-dlp exited {rc}")
        finally:
            if proc.stdout:
                proc.stdout.close()
            if proc.poll() is None:
                proc.terminate()
        # find produced file
        if os.path.exists(dest):
            return dest
        base = os.path.join(out_dir, stem)
        for f in sorted(os.listdir(out_dir), key=lambda x: os.path.getmtime(os.path.join(out_dir, x)), reverse=True):
            if f.startswith(os.path.basename(stem)) or f.startswith(os.path.splitext(os.path.basename(dest))[0]):
                return os.path.join(out_dir, f)
        # newest file in dir
        if os.listdir(out_dir):
            newest = max((os.path.join(out_dir, f) for f in os.listdir(out_dir)), key=os.path.getmtime)
            return newest
        raise DownloadError("yt-dlp produced no output")

