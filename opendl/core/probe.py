"""URL probing: size, range support, filename, content-type."""
from __future__ import annotations

import os
import re
import socket
from dataclasses import dataclass
from email.header import decode_header
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, unquote_to_bytes, urlparse
from urllib.request import HTTPRedirectHandler, Request

from .net import DEFAULT_USER_AGENT, build_safe_opener, normalize_iri, ssl_context_for

_MIME_EXT_MAP = {
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/gzip": ".gz",
    "application/x-gzip": ".gz",
    "application/x-tar": ".tar",
    "application/x-7z-compressed": ".7z",
    "application/x-rar-compressed": ".rar",
    "application/vnd.rar": ".rar",
    "application/x-xz": ".xz",
    "application/zstd": ".zst",
    "application/x-bzip2": ".bz2",
    "application/x-iso9660-image": ".iso",
    "application/vnd.debian.binary-package": ".deb",
    "application/x-rpm": ".rpm",
    "application/vnd.android.package-archive": ".apk",
    "application/x-msdownload": ".exe",
    "application/x-msi": ".msi",
    "application/x-apple-diskimage": ".dmg",
    "application/json": ".json",
    "application/xml": ".xml",
    "application/wasm": ".wasm",
    "application/epub+zip": ".epub",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
    "video/quicktime": ".mov",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/wav": ".wav",
    "audio/mp4": ".m4a",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "text/csv": ".csv",
    "text/plain": ".txt",
}


@dataclass
class ProbeInfo:
    url: str
    final_url: str
    size: int = -1  # -1 unknown
    supports_ranges: bool = False
    filename: Optional[str] = None
    content_type: Optional[str] = None
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    blocked_redirect: Optional[str] = None


def sanitize_filename(name: str) -> str:
    name = unquote(name).strip().replace("\\", "/").split("/")[-1]
    name = name.replace("\x00", "")
    # block traversal / reserved
    while ".." in name:
        name = name.replace("..", ".")
    name = name.strip(" .")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name[:255].strip(" .")
    if not name:
        name = "download"
    # Windows reserved names
    stem = name.split(".")[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
                "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"}:
        name = "_" + name
    return name[:255].rstrip(" .") or "download"


def _decode_rfc2047(raw: str) -> str:
    if "=?" not in raw or "?=" not in raw:
        return raw
    try:
        parts = decode_header(raw)
        out: list[str] = []
        for chunk, enc in parts:
            if isinstance(chunk, bytes):
                out.append(chunk.decode(enc or "utf-8", errors="replace"))
            else:
                out.append(str(chunk))
        return "".join(out)
    except Exception:
        return raw


def _infer_ext_from_content_type(content_type: Optional[str]) -> str:
    if not content_type:
        return ""
    mime = str(content_type).split(";", 1)[0].strip().lower()
    return _MIME_EXT_MAP.get(mime, "")


def _filename_from_headers(headers, url: str) -> Optional[str]:
    cd = headers.get("Content-Disposition") or headers.get("content-disposition")
    ct = headers.get("Content-Type") or headers.get("content-type")
    if cd:
        # 1) RFC 5987 filename*=charset'lang'value (any charset)
        m = re.search(r"filename\*\s*=\s*([^'\s;]+)'[^']*'\s*\"?([^;\"]+)\"?", cd, re.I)
        if m:
            charset = (m.group(1) or "utf-8").strip()
            val = m.group(2).strip().strip('"')
            try:
                decoded = unquote_to_bytes(val).decode(charset, errors="replace")
            except LookupError:
                decoded = unquote(val)
            return sanitize_filename(decoded)
        # 2) Quoted filename="..."
        m = re.search(r'filename\s*=\s*"((?:\\.|[^"\\])+)"', cd, re.I)
        if m:
            raw_fn = re.sub(r'\\(.)', r'\1', m.group(1)).strip()
            return sanitize_filename(_decode_rfc2047(raw_fn))
        # 3) Unquoted filename=... (may contain spaces up to `;`)
        m = re.search(r"filename\s*=\s*([^;]+)", cd, re.I)
        if m:
            raw_fn = m.group(1).strip().strip('"').strip("'")
            if raw_fn:
                return sanitize_filename(_decode_rfc2047(raw_fn))
    path = urlparse(url).path
    base = path.rsplit("/", 1)[-1]
    if base:
        fn = sanitize_filename(base)
        if "." not in fn:
            ext = _infer_ext_from_content_type(ct)
            if ext:
                fn = sanitize_filename(fn + ext)
        return fn
    ext = _infer_ext_from_content_type(ct)
    if ext:
        return sanitize_filename("download" + ext)
    return None


def _origin_of(url: str) -> tuple[str, str, int]:
    p = urlparse(url)
    scheme = (p.scheme or "http").lower()
    host = (p.hostname or "").lower()
    port = p.port or (443 if scheme == "https" else 80)
    return scheme, host, port


def _strip_sensitive_headers(hdrs: dict) -> dict:
    return {k: v for k, v in hdrs.items() if k.lower() not in ("authorization", "cookie")}


def _default_probe_headers(hdrs: dict) -> dict:
    out = dict(hdrs)
    low = {k.lower() for k in out}
    if "user-agent" not in low:
        out["User-Agent"] = DEFAULT_USER_AGENT
    if "accept" not in low:
        out["Accept"] = "*/*"
    if "accept-encoding" not in low:
        out["Accept-Encoding"] = "identity"
    return out


def _remove_header_ci(req: Request, name: str) -> None:
    target = name.lower()
    for d in (req.headers, req.unredirected_hdrs):
        for k in [k for k in d if k.lower() == target]:
            d.pop(k, None)


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Re-validate every redirect target; strip sensitive headers across origins."""

    def __init__(self, initial_url: str, guard=None, auth=None, base_headers: Optional[dict] = None):
        super().__init__()
        self.initial_origin = _origin_of(initial_url)
        self.guard = guard
        self.auth = auth
        self.base_headers = dict(base_headers or {})
        self.blocked_target: Optional[str] = None

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = normalize_iri(newurl)
        scheme = urlparse(newurl).scheme.lower()
        if scheme not in ("http", "https"):
            self.blocked_target = newurl
            raise HTTPError(newurl, code, "blocked redirect scheme", headers, fp)
        if self.guard is not None and not self.guard(newurl):
            self.blocked_target = newurl
            raise HTTPError(newurl, code, "blocked redirect", headers, fp)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            old_origin = _origin_of(req.full_url)
            new_origin = _origin_of(newurl)
            origin_changed = (old_origin != new_origin) or (new_origin != self.initial_origin)
            if origin_changed:
                # Never leak source-origin auth/cookies across cross-origin redirects.
                _remove_header_ci(new_req, "Authorization")
                _remove_header_ci(new_req, "Cookie")
                base = _strip_sensitive_headers(self.base_headers)
            else:
                base = dict(self.base_headers)
            if self.auth is not None and hasattr(self.auth, "headers_for"):
                for k, v in self.auth.headers_for(newurl, base).items():
                    new_req.add_unredirected_header(k, v)
        return new_req


def _is_hard_unreachable(exc: Exception) -> bool:
    reason = exc.reason if isinstance(exc, URLError) else exc
    return isinstance(reason, (ConnectionRefusedError, socket.gaierror))


def _is_transient_probe_error(exc: Exception) -> bool:
    if isinstance(exc, HTTPError):
        return exc.code in (408, 429, 500, 502, 503, 504)
    reason = exc.reason if isinstance(exc, URLError) else exc
    if _is_hard_unreachable(exc):
        return False
    return isinstance(reason, (TimeoutError, socket.timeout, ConnectionResetError, ConnectionAbortedError, OSError)) or (
        type(reason).__name__ in ("SSLEOFError", "SSLError", "RemoteDisconnected", "IncompleteRead", "ProtocolError")
    )


def probe(
    url: str,
    headers: Optional[dict] = None,
    timeout: int = 30,
    redirect_guard=None,
    auth=None,
    *,
    proxy_mode: str = "system",
    proxy_url: Optional[str] = None,
    retries: int = 1,
) -> ProbeInfo:
    import time

    url = normalize_iri(url)
    base_headers = _default_probe_headers(dict(headers or {}))
    req_headers = auth.headers_for(url, base_headers) if (auth is not None and hasattr(auth, "headers_for")) else dict(base_headers)
    proxy = auth.proxy_for(url) if (auth is not None and hasattr(auth, "proxy_for")) else None
    ssl_ctx = ssl_context_for(auth, url)
    info = ProbeInfo(url=url, final_url=url)
    max_attempts = 1 + max(0, int(retries))

    for attempt in range(max_attempts):
        # 1) HEAD
        head_unreachable = False
        head_transient = False
        got_head_http = False
        redir_handler = _SafeRedirectHandler(url, redirect_guard, auth=auth, base_headers=base_headers)
        opener = build_safe_opener(
            url, redir_handler, proxy=proxy, ssl_context=ssl_ctx,
            proxy_mode=proxy_mode, proxy_url=proxy_url,
        )
        try:
            req = Request(url, method="HEAD", headers=req_headers)
            with opener.open(req, timeout=timeout) as resp:
                got_head_http = True
                info.final_url = resp.geturl()
                h = resp.headers
                cl = h.get("Content-Length")
                if cl and cl.isdigit():
                    info.size = int(cl)
                ar = (h.get("Accept-Ranges") or "").lower()
                info.supports_ranges = ar == "bytes"
                info.content_type = h.get("Content-Type")
                info.etag = h.get("ETag")
                info.last_modified = h.get("Last-Modified")
                info.filename = _filename_from_headers(h, info.final_url)
        except HTTPError as exc:
            if redir_handler.blocked_target:
                info.blocked_redirect = redir_handler.blocked_target
                return info
            got_head_http = not _is_transient_probe_error(exc)
            head_transient = _is_transient_probe_error(exc)
        except Exception as exc:
            if redir_handler.blocked_target:
                info.blocked_redirect = redir_handler.blocked_target
                return info
            head_unreachable = _is_hard_unreachable(exc)
            head_transient = _is_transient_probe_error(exc)

        # 2) ranged GET probe if HEAD didn't give size/ranges (and host wasn't hard-unreachable)
        get_transient = False
        got_get_http = False
        if not head_unreachable and (info.size < 0 or not info.supports_ranges):
            redir_handler2 = _SafeRedirectHandler(url, redirect_guard, auth=auth, base_headers=base_headers)
            opener2 = build_safe_opener(
                url, redir_handler2, proxy=proxy, ssl_context=ssl_ctx,
                proxy_mode=proxy_mode, proxy_url=proxy_url,
            )
            try:
                req = Request(url, headers={**req_headers, "Range": "bytes=0-0"})
                with opener2.open(req, timeout=timeout) as resp:
                    got_get_http = True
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
                    if not info.last_modified:
                        info.last_modified = h.get("Last-Modified")
                    if not info.filename:
                        info.filename = _filename_from_headers(h, info.final_url)
            except HTTPError as exc:
                if redir_handler2.blocked_target:
                    info.blocked_redirect = redir_handler2.blocked_target
                    return info
                # Genuine zero-byte file returns HTTP 416 `Content-Range: bytes */0` for `Range: bytes=0-0`.
                if exc.code == 416 and exc.headers is not None:
                    cr416 = exc.headers.get("Content-Range") or ""
                    m416 = re.match(r"\s*bytes\s+\*/(\d+)\s*$", cr416, re.I)
                    if m416 and int(m416.group(1)) == 0:
                        info.size = 0
                        info.supports_ranges = True
                        if not info.content_type:
                            info.content_type = exc.headers.get("Content-Type")
                        if not info.filename:
                            info.filename = _filename_from_headers(exc.headers, info.final_url)
                        got_get_http = True
                        break
                got_get_http = not _is_transient_probe_error(exc)
                get_transient = _is_transient_probe_error(exc)
            except Exception as exc:
                if redir_handler2.blocked_target:
                    info.blocked_redirect = redir_handler2.blocked_target
                    return info
                get_transient = _is_transient_probe_error(exc)

        if info.size >= 0 and info.supports_ranges:
            break
        if got_head_http or got_get_http or head_unreachable or not (head_transient or get_transient):
            break
        if attempt + 1 < max_attempts:
            time.sleep(0.4)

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


def _registrable_site(host: str) -> str:
    h = (host or "").strip().lower().rstrip(".")
    if not h or h == "localhost":
        return h
    # IP literals compare by exact host
    if all(c.isdigit() or c == "." for c in h) or ":" in h:
        return h
    parts = [p for p in h.split(".") if p]
    if len(parts) <= 2:
        return h
    # Handle common two-level public suffixes cleanly (co.uk, com.au, org.uk, etc.)
    if len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net", "gov", "edu", "ac") and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def build_browser_headers(
    url: str,
    *,
    referer: Optional[str] = None,
    existing: Optional[dict] = None,
) -> dict:
    """Derive browser-fidelity Sec-Fetch-* headers without overwriting caller headers."""
    out = dict(existing or {})
    low = {k.lower(): k for k in out}
    eff_ref = referer or (out.get(low["referer"]) if "referer" in low else None)
    if eff_ref and "referer" not in low:
        out["Referer"] = str(eff_ref)
        low["referer"] = "Referer"

    if "sec-fetch-site" not in low:
        if not eff_ref:
            site = "none"
        else:
            u_orig = _origin_of(url)
            r_orig = _origin_of(str(eff_ref))
            if u_orig == r_orig:
                site = "same-origin"
            elif u_orig[0] == r_orig[0] and _registrable_site(u_orig[1]) == _registrable_site(r_orig[1]):
                site = "same-site"
            else:
                site = "cross-site"
        out["Sec-Fetch-Site"] = site
    if "sec-fetch-mode" not in low:
        out["Sec-Fetch-Mode"] = "navigate"
    if "sec-fetch-dest" not in low:
        out["Sec-Fetch-Dest"] = "document"
    if "sec-fetch-user" not in low:
        out["Sec-Fetch-User"] = "?1"
    return out

