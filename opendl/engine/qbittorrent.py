"""Optional qBittorrent Web API adapter (ls-torrent-tui-style). Requires a running qBittorrent."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from ..core.errors import DownloadError
from ..core.net import urlopen_safe


class QBittorrentAdapter:
    def __init__(self, base_url: str = "http://127.0.0.1:8080", username: str = "admin", password: str = "adminadmin"):
        self.base = base_url.rstrip("/")
        self.username = username
        self.password = password
        self._cookie = None

    def _req(self, path: str, data=None, headers=None, method="POST"):
        h = dict(headers or {})
        if self._cookie:
            h["Cookie"] = self._cookie
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
        req = urllib.request.Request(self.base + path, data=body, headers=h, method=method)
        with urlopen_safe(req, timeout=15) as resp:
            sc = resp.headers.get("Set-Cookie")
            if sc and "SID=" in sc:
                self._cookie = sc.split(";", 1)[0]
            raw = resp.read().decode()
            return json.loads(raw) if raw.strip().startswith(("{", "[")) else raw

    def login(self) -> bool:
        r = self._req("/api/v2/auth/login", {"username": self.username, "password": self.password})
        return r == "Ok." or r is True

    def add_torrent_url(self, url: str, save_path: str = "") -> bool:
        data = {"urls": url}
        if save_path:
            data["savepath"] = save_path
        r = self._req("/api/v2/torrents/add", data)
        return r == "Ok." or r == "" or r is None

    def add_torrent_file(self, path: str, save_path: str = "") -> bool:
        """Upload a local .torrent via multipart/form-data."""
        boundary = "----opendl" + uuid.uuid4().hex
        with open(path, "rb") as f:
            payload = f.read()
        parts = []

        def field(name, value):
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())

        if save_path:
            field("savepath", save_path)
        safe_name = os.path.basename(path).replace('"', "_")
        parts.append(
            (f"--{boundary}\r\nContent-Disposition: form-data; name=\"torrents\"; "
             f"filename=\"{safe_name}\"\r\nContent-Type: application/x-bittorrent\r\n\r\n").encode()
            + payload + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        if self._cookie:
            headers["Cookie"] = self._cookie
        req = urllib.request.Request(self.base + "/api/v2/torrents/add", data=body, headers=headers, method="POST")
        with urlopen_safe(req, timeout=30) as resp:
            sc = resp.headers.get("Set-Cookie")
            if sc and "SID=" in sc:
                self._cookie = sc.split(";", 1)[0]
            raw = resp.read().decode(errors="replace")
        return raw.strip() in ("", "Ok.") or raw is None

    def list_torrents(self) -> list:
        return self._req("/api/v2/torrents/info", method="GET") or []

    def torrent_info(self, hashes: str) -> list:
        return self._req("/api/v2/torrents/info?hashes=" + urllib.parse.quote(hashes), method="GET") or []

    def pause(self, hashes: str = "all") -> None:
        try:
            self._req("/api/v2/torrents/pause", {"hashes": hashes})
        except urllib.error.HTTPError as e:
            if e.code == 404:
                self._req("/api/v2/torrents/stop", {"hashes": hashes})
            else:
                raise

    def resume(self, hashes: str = "all") -> None:
        try:
            self._req("/api/v2/torrents/resume", {"hashes": hashes})
        except urllib.error.HTTPError as e:
            if e.code == 404:
                self._req("/api/v2/torrents/start", {"hashes": hashes})
            else:
                raise

    def delete(self, hashes: str, delete_files: bool = False) -> None:
        self._req("/api/v2/torrents/delete", {"hashes": hashes, "deleteFiles": "true" if delete_files else "false"})

    def search_start(self, pattern: str, plugins: str = "all", category: str = "all") -> int:
        r = self._req("/api/v2/search/start", {"pattern": pattern, "plugins": plugins, "category": category})
        return r.get("id") if isinstance(r, dict) else 0

    def search_results(self, search_id: int) -> dict:
        return self._req(f"/api/v2/search/results?id={search_id}", method="GET")


class QBittorrentEngine:
    """Download torrents through a running qBittorrent Web API."""
    name = "qbittorrent"

    def __init__(self, base_url: str | None = None, username: str | None = None,
                 password: str | None = None):
        self.base_url = base_url or os.environ.get("OPENDL_QBITTORRENT_URL", "http://127.0.0.1:8080")
        self.username = username or os.environ.get("OPENDL_QBITTORRENT_USER", "admin")
        self.password = password or os.environ.get("OPENDL_QBITTORRENT_PASS", "adminadmin")

    def download(self, url, dest, *, connections=4, speed_limit=0, retries=3, headers=None,
                 progress=None, stop_event=None, pause_event=None, checksum_type="sha256",
                 checksum=None, timeout=30, redirect_guard=None, domain_limiter=None,
                 auth=None, limiter=None) -> str:
        if not (url.lower().startswith("magnet:") or url.lower().split("?", 1)[0].endswith(".torrent")
                or os.path.isfile(url)):
            raise DownloadError("qbittorrent backend only supports magnet/.torrent URLs")
        dest = os.path.abspath(dest)
        save_dir = os.path.dirname(dest) or "."
        os.makedirs(save_dir, exist_ok=True)
        qb = QBittorrentAdapter(self.base_url, self.username, self.password)
        try:
            if not qb.login():
                raise DownloadError("qBittorrent login failed")
        except Exception as e:  # noqa
            raise DownloadError(f"qBittorrent unavailable: {e}")
        before = {t.get("hash") for t in qb.list_torrents()}
        if os.path.isfile(url):
            ok = qb.add_torrent_file(url, save_path=save_dir)
        else:
            ok = qb.add_torrent_url(url, save_path=save_dir)
        if not ok:
            raise DownloadError("qBittorrent rejected the torrent")
        info = None
        h = None
        for _ in range(100):
            if stop_event is not None and stop_event.is_set():
                raise DownloadError("canceled")
            new = [t for t in qb.list_torrents() if t.get("hash") not in before]
            if new:
                info = new[0]
                h = info.get("hash")
                break
            time.sleep(0.2)
        if not h:
            raise DownloadError("qBittorrent did not register the torrent")
        while True:
            if stop_event is not None and stop_event.is_set():
                try:
                    qb.delete(h, delete_files=False)
                except Exception:
                    pass
                raise DownloadError("canceled")
            if pause_event is not None and pause_event.is_set():
                try:
                    qb.pause(h)
                except Exception:
                    pass
                while pause_event.is_set():
                    time.sleep(0.1)
                    if stop_event is not None and stop_event.is_set():
                        try:
                            qb.delete(h, delete_files=False)
                        except Exception:
                            pass
                        raise DownloadError("canceled")
                try:
                    qb.resume(h)
                except Exception:
                    pass
            rows = qb.torrent_info(h)
            if not rows:
                raise DownloadError("qBittorrent lost the torrent")
            info = rows[0]
            total = int(info.get("size") or 0)
            done = int(float(info.get("progress") or 0) * total) if total else int(info.get("completed") or 0)
            if progress:
                progress(done, total)
            state = str(info.get("state") or "")
            if state in ("error", "missingFiles"):
                raise DownloadError(f"qBittorrent state={state}")
            if info.get("progress") is not None and float(info.get("progress") or 0) >= 1.0:
                break
            time.sleep(0.5)
        content = info.get("content_path") or ""
        if content and os.path.exists(content):
            return content
        fallback = os.path.join(info.get("save_path") or save_dir, info.get("name") or os.path.basename(dest))
        if os.path.exists(fallback):
            return fallback
        raise DownloadError("qBittorrent finished but output path is missing")
