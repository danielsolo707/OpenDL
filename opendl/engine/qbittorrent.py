"""Optional qBittorrent Web API adapter (ls-torrent-tui-style). Requires a running qBittorrent."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from typing import Optional

from ..core.errors import DownloadError
from ..core.net import urlopen_safe


class QBittorrentAdapter:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        username: Optional[str] = None,
        password: Optional[str] = None,
    ):
        self.base = base_url.rstrip("/")
        self.username = username
        self.password = password
        self._cookie: Optional[str] = None

    @staticmethod
    def _extract_sid(headers) -> Optional[str]:
        cookies = headers.get_all("Set-Cookie") if hasattr(headers, "get_all") else []
        if not cookies:
            sc = headers.get("Set-Cookie")
            cookies = [sc] if sc else []
        for sc in cookies:
            if sc and "SID=" in sc:
                for part in sc.split(";"):
                    part = part.strip()
                    if part.startswith("SID="):
                        return part
                return sc.split(";", 1)[0].strip()
        return None

    def _req(self, path: str, data=None, headers=None, method="POST"):
        h = dict(headers or {})
        if self._cookie:
            h["Cookie"] = self._cookie
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
        req = urllib.request.Request(self.base + path, data=body, headers=h, method=method)
        with urlopen_safe(req, timeout=15) as resp:
            sid = self._extract_sid(resp.headers)
            if sid:
                self._cookie = sid
            raw = resp.read().decode()
            return json.loads(raw) if raw.strip().startswith(("{", "[")) else raw

    def login(self) -> bool:
        if not self.username or not self.password:
            raise DownloadError(
                "qBittorrent credentials not configured; set OPENDL_QBITTORRENT_USER and OPENDL_QBITTORRENT_PASS"
            )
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
            sid = self._extract_sid(resp.headers)
            if sid:
                self._cookie = sid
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

    def set_download_limit(self, hashes: str, limit_bytes_per_sec: int) -> None:
        self._req("/api/v2/torrents/setDownloadLimit",
                  {"hashes": hashes, "limit": int(limit_bytes_per_sec)})

    def delete(self, hashes: str, delete_files: bool = False) -> None:
        self._req("/api/v2/torrents/delete", {"hashes": hashes, "deleteFiles": "true" if delete_files else "false"})

    def search_start(self, pattern: str, plugins: str = "all", category: str = "all") -> int:
        r = self._req("/api/v2/search/start", {"pattern": pattern, "plugins": plugins, "category": category})
        return int(r.get("id") or 0) if isinstance(r, dict) else 0

    def search_results(self, search_id: int) -> dict:
        return self._req(f"/api/v2/search/results?id={search_id}", method="GET")


class QBittorrentEngine:
    """Download torrents through a running qBittorrent Web API."""
    name = "qbittorrent"

    def __init__(self, base_url: str | None = None, username: str | None = None,
                 password: str | None = None):
        self.base_url = base_url or os.environ.get("OPENDL_QBITTORRENT_URL", "http://127.0.0.1:8080")
        self.username = username if username is not None else (os.environ.get("OPENDL_QBITTORRENT_USER") or None)
        self.password = password if password is not None else (os.environ.get("OPENDL_QBITTORRENT_PASS") or None)

    @staticmethod
    def _extract_magnet_hash(url: str) -> Optional[str]:
        if not url.lower().startswith("magnet:"):
            return None
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        for xt in qs.get("xt") or []:
            low = xt.lower()
            if low.startswith("urn:btih:"):
                h = low[len("urn:btih:"):].strip()
                if len(h) == 40:
                    return h
        return None

    def download(self, url, dest, *, connections=4, speed_limit=0, retries=3, headers=None,
                 progress=None, stop_event=None, pause_event=None, checksum_type="sha256",
                 checksum=None, timeout=30, redirect_guard=None, domain_limiter=None,
                 auth=None, limiter=None) -> str:
        if not (url.lower().startswith("magnet:") or url.lower().split("?", 1)[0].endswith(".torrent")
                or os.path.isfile(url)):
            raise DownloadError("qbittorrent backend only supports magnet/.torrent URLs")
        if not self.username or not self.password:
            raise DownloadError(
                "qBittorrent credentials not configured; set OPENDL_QBITTORRENT_USER and OPENDL_QBITTORRENT_PASS"
            )
        dest = os.path.abspath(dest)
        save_dir = os.path.dirname(dest) or "."
        os.makedirs(save_dir, exist_ok=True)
        qb = QBittorrentAdapter(self.base_url, self.username, self.password)
        try:
            if not qb.login():
                raise DownloadError("qBittorrent login failed")
        except DownloadError:
            raise
        except Exception as e:  # noqa
            raise DownloadError(f"qBittorrent unavailable: {e}")
        expected_hash = self._extract_magnet_hash(url)
        before_list = qb.list_torrents()
        before = {t.get("hash") for t in before_list}
        if os.path.isfile(url):
            ok = qb.add_torrent_file(url, save_path=save_dir)
        else:
            ok = qb.add_torrent_url(url, save_path=save_dir)
        if not ok:
            raise DownloadError("qBittorrent rejected the torrent")
        info = None
        h = None
        if expected_hash and expected_hash in before:
            existing = qb.torrent_info(expected_hash)
            if existing:
                info = existing[0]
                h = info.get("hash")
        for _ in range(100):
            if h:
                break
            if stop_event is not None and stop_event.is_set():
                raise DownloadError("canceled")
            cur_list = qb.list_torrents()
            if expected_hash:
                matched = [t for t in cur_list if str(t.get("hash") or "").lower() == expected_hash]
                if matched:
                    info = matched[0]
                    h = info.get("hash")
                    break
            new = [t for t in cur_list if t.get("hash") not in before]
            if new:
                # Prefer a torrent whose save_path matches our save_dir if multiple added concurrently.
                norm_save = os.path.normcase(os.path.abspath(save_dir))
                exact = [t for t in new if os.path.normcase(os.path.abspath(t.get("save_path") or "")) == norm_save]
                info = exact[0] if exact else new[0]
                h = info.get("hash")
                break
            time.sleep(0.2)
        if not h:
            raise DownloadError(
                "qBittorrent did not register the torrent within 20s; when added by URL, "
                "qBittorrent itself must fetch the .torrent file, so check its network/proxy "
                "settings or add a magnet link / local .torrent file instead"
            )
        if speed_limit:
            # Per-job limits (incl. Snail Mode) must reach qBittorrent; without this
            # the backend silently downloads at full speed.
            try:
                qb.set_download_limit(h, int(speed_limit))
            except Exception as e:  # noqa
                raise DownloadError(f"qBittorrent rejected the download speed limit: {e}")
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
            if (
                info.get("progress") is not None
                and float(info.get("progress") or 0) >= 1.0
                and state not in ("moving", "checkingUP", "checkingDL", "checkingResumeData", "allocating")
            ):
                break
            time.sleep(0.5)
        content = info.get("content_path") or ""
        if content and os.path.exists(content):
            return content
        fallback = os.path.join(info.get("save_path") or save_dir, info.get("name") or os.path.basename(dest))
        if os.path.exists(fallback):
            return fallback
        raise DownloadError("qBittorrent finished but output path is missing")
