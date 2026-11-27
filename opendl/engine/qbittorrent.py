"""Optional qBittorrent Web API adapter (ls-torrent-tui-style). Requires a running qBittorrent."""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request

from .http import DownloadError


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
        with urllib.request.urlopen(req, timeout=15) as resp:
            # capture session cookie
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

    def list_torrents(self) -> list:
        return self._req("/api/v2/torrents/info", method="GET") or []

    def pause(self, hashes: str = "all") -> None:
        self._req("/api/v2/torrents/pause", {"hashes": hashes})

    def resume(self, hashes: str = "all") -> None:
        self._req("/api/v2/torrents/resume", {"hashes": hashes})

    def delete(self, hashes: str, delete_files: bool = False) -> None:
        self._req("/api/v2/torrents/delete", {"hashes": hashes, "deleteFiles": "true" if delete_files else "false"})

    def search_start(self, pattern: str, plugins: str = "all", category: str = "all") -> int:
        r = self._req("/api/v2/search/start", {"pattern": pattern, "plugins": plugins, "category": category})
        return r.get("id") if isinstance(r, dict) else 0

    def search_results(self, search_id: int) -> dict:
        return self._req(f"/api/v2/search/results?id={search_id}", method="GET")
