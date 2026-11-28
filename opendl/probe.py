"""URL probing: size, range support, filename, content-type."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Optional
from urllib.error import HTTPError
from urllib.parse import urlparse, unquote
from urllib.request import Request, HTTPRedirectHandler

from .net import build_safe_opener, ssl_context_for


@dataclass
class ProbeInfo:
    url: str
    final_url: str
    size: int = -1  # -1 unknown
    supports_ranges: bool = False
    filename: Optional[str] = None
    content_type: Optional[str] = None
    etag: Optional[str] = None
    blocked_redirect: Optional[str] = None


def sanitize_filename(name: str) -> str:
    name = unquote(name).strip().replace("\\", "/").split("/")[-1]
    name = name.replace("\x00", "")
    # block traversal / reserved
    name = name.replace("..", ".").strip(" .")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    if not name:
        name = "download"
    # Windows reserved names
    stem = name.split(".")[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
                "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"}:
        name = "_" + name
    return name[:255]


def _filename_from_headers(headers, url: str) -> Optional[str]:
    cd = headers.get("Content-Disposition") or headers.get("content-disposition")
    if cd:
        m = re.search(r"filename\*=(?:UTF-8|utf-8|iso-8859-1)''([^;\"]+)", cd, re.I)
        if m:
            return sanitize_filename(m.group(1).strip().strip('"'))
        m = re.search(r'filename="?([^";]+)"?', cd, re.I)
        if m:
            return sanitize_filename(m.group(1))
    path = urlparse(url).path
    base = path.rsplit("/", 1)[-1]
    if base:
        return sanitize_filename(base)
    return None


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Re-validate every redirect target; strip sensitive headers across origins."""

    def __init__(self, guard=None, auth=None, base_headers: Optional[dict] = None):
        super().__init__()
        self.guard = guard
        self.auth = auth
        self.base_headers = dict(base_headers or {})
        self.blocked_target: Optional[str] = None

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.guard is not None and not self.guard(newurl):
            self.blocked_target = newurl
            raise HTTPError(newurl, code, "blocked redirect", headers, fp)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            old_host = (urlparse(req.full_url).hostname or "").lower()
            new_host = (urlparse(newurl).hostname or "").lower()
            if old_host != new_host:
                # Never leak source-origin auth/cookies across cross-origin redirects.
                for hname in ("Authorization", "Cookie"):
                    new_req.remove_header(hname)
            if self.auth is not None and hasattr(self.auth, "headers_for"):
                for k, v in self.auth.headers_for(newurl, self.base_headers).items():
                    new_req.add_unredirected_header(k, v)
        return new_req


def probe(url: str, headers: Optional[dict] = None, timeout: int = 30,
          redirect_guard=None, auth=None) -> ProbeInfo:
    base_headers = dict(headers or {})
    req_headers = auth.headers_for(url, base_headers) if (auth is not None and hasattr(auth, "headers_for")) else dict(base_headers)
    proxy = auth.proxy_for(url) if (auth is not None and hasattr(auth, "proxy_for")) else None
    ssl_ctx = ssl_context_for(auth, url)
    info = ProbeInfo(url=url, final_url=url)
    redir_handler = _SafeRedirectHandler(redirect_guard, auth=auth, base_headers=base_headers)
    opener = build_safe_opener(url, redir_handler, proxy=proxy, ssl_context=ssl_ctx)

    # 1) HEAD
    head_unreachable = False
    try:
        req = Request(url, method="HEAD", headers=req_headers)
        with opener.open(req, timeout=timeout) as resp:
            info.final_url = resp.geturl()
            h = resp.headers
            cl = h.get("Content-Length")
            if cl and cl.isdigit():
                info.size = int(cl)
            ar = (h.get("Accept-Ranges") or "").lower()
            info.supports_ranges = ar == "bytes"
            info.content_type = h.get("Content-Type")
            info.etag = h.get("ETag")
            info.filename = _filename_from_headers(h, info.final_url)
    except HTTPError:
        if redir_handler.blocked_target:
            info.blocked_redirect = redir_handler.blocked_target
            return info
    except Exception:
        if redir_handler.blocked_target:
            info.blocked_redirect = redir_handler.blocked_target
            return info
        head_unreachable = True

    # 2) ranged GET probe if HEAD didn't give size/ranges (and host wasn't unreachable)
    if not head_unreachable and (info.size < 0 or not info.supports_ranges):
        redir_handler2 = _SafeRedirectHandler(redirect_guard, auth=auth, base_headers=base_headers)
        opener2 = build_safe_opener(url, redir_handler2, proxy=proxy, ssl_context=ssl_ctx)
        try:
            req = Request(url, headers={**req_headers, "Range": "bytes=0-0"})
            with opener2.open(req, timeout=timeout) as resp:
                info.final_url = resp.geturl()
                h = resp.headers
                status = getattr(resp, "status", resp.getcode())
                cr = h.get("Content-Range") or ""
                if status == 206 and "/" in cr:
                    total = cr.rsplit("/", 1)[-1].strip()
                    # `bytes 0-0/*` means unknown total: the chunk length is NOT the size.
                    if total.isdigit():
                        info.size = int(total)
                    info.supports_ranges = True
                ar = (h.get("Accept-Ranges") or "").lower()
                if ar == "bytes":
                    info.supports_ranges = True
                if info.size < 0 and status != 206:
                    cl = h.get("Content-Length")
                    if cl and cl.isdigit():
                        info.size = int(cl)
                if not info.content_type:
                    info.content_type = h.get("Content-Type")
                if not info.etag:
                    info.etag = h.get("ETag")
                if not info.filename:
                    info.filename = _filename_from_headers(h, info.final_url)
        except Exception:
            if redir_handler2.blocked_target:
                info.blocked_redirect = redir_handler2.blocked_target
                return info

    if not info.filename:
        info.filename = sanitize_filename(urlparse(info.final_url).path.rsplit("/", 1)[-1] or "download")
    return info


def detect_protocol(url: str) -> str:
    scheme = urlparse(url).scheme.lower()
    low = url.lower()
    # content-based hints take precedence over scheme
    if low.endswith(".torrent") or scheme == "magnet":
        return "bittorrent"
    if low.endswith(".metalink") or low.endswith(".meta4"):
        return "metalink"
    if scheme in ("http", "https"):
        return scheme
    if scheme == "ftp":
        return "ftp"
    if scheme == "sftp":
        return "sftp"
    if scheme == "file":
        return "file"
    # local filesystem path (POSIX, Windows drive, or scheme-less)
    if scheme == "" and os.path.exists(url):
        return "file"
    if len(scheme) == 1 and len(url) >= 2 and url[1] == ":":  # Windows drive letter
        return "file"
    return scheme or "http"
