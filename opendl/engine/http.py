"""Pure-Python multi-segment HTTP(S) downloader with FDM-style spans, resume, proxy, speed limit, retries, checksum."""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import socket
import threading
import time
import zlib
from email.utils import parsedate_to_datetime
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from ..core.errors import ChecksumMismatchError, DownloadError, DownloadPaused, file_checksum, validate_checksum_type
from ..core.fsutil import (
    AsyncFileWriter,
    check_disk_space_and_writable,
    is_permanent_disk_error,
    quarantine_file,
    replace_with_retry,
)
from ..core.net import (
    DEFAULT_USER_AGENT,
    ProxiedHTTPConnection,
    ProxiedHTTPSConnection,
    is_loopback_host,
    normalize_iri,
    resolve_proxy_for,
    ssl_context_for,
)
from ..core.probe import (
    ProbeInfo,
    _filename_from_headers,
    _origin_of,
    _registrable_site,
    _strip_sensitive_headers,
    build_browser_headers,
    probe,
)
from ..core.ratelimit import RateLimiter
from ..core.transfer import make_transfer_snapshot

CHUNK = 65536
MIN_SPLIT_BYTES = 307200  # 300 KiB minimum remaining bytes for splitting large files
PREALLOC_WINDOW_BYTES = 30 * 1024 * 1024
PREALLOC_HEADROOM_BYTES = 130 * 1024 * 1024
_REDIRECT_CODES = (301, 302, 303, 307, 308)
_PERMANENT_HTTP_ERRORS = {400, 401, 403, 404, 405, 407, 410, 451}
_RAMP_HALT_HTTP_ERRORS = {429, 503}
_TRANSIENT_HTTP_ERRORS = {408, 429, 500, 502, 503, 504}
_TRANSIENT_NET_ERRORS = {
    "SSLEOFError", "SSLError", "ConnectionResetError", "ConnectionAbortedError",
    "TimeoutError", "RemoteDisconnected", "IncompleteRead", "ProtocolError",
}
_OFFLINE_ERRNOS = frozenset(
    e for e in (
        getattr(__import__("errno"), "ENETUNREACH", None),
        getattr(__import__("errno"), "EHOSTUNREACH", None),
        getattr(__import__("errno"), "ENETDOWN", None),
        getattr(__import__("errno"), "EHOSTDOWN", None),
    ) if e is not None
)
_OFFLINE_WINERRORS = frozenset({10050, 10051, 10064, 10065, 11001, 11002, 11004})
_NON_HTML_EXTS = frozenset({
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar", ".lz4",
    ".iso", ".img", ".dmg", ".exe", ".msi", ".msix", ".deb", ".rpm", ".apk", ".appimage", ".pkg", ".whl",
    ".bin", ".dat", ".rom", ".wasm", ".so", ".dll", ".dylib",
    ".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".ts", ".flv",
    ".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus",
    ".pdf", ".docx", ".xlsx", ".pptx", ".epub", ".csv",
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff", ".ico", ".avif",
    ".safetensors", ".gguf", ".pt", ".pth", ".onnx", ".ckpt", ".parquet", ".sqlite", ".db",
})
_HTML_EXTS = frozenset({".html", ".htm", ".xhtml", ".shtml", ".php", ".asp", ".aspx", ".jsp"})


def _parse_retry_after(value: Optional[str], *, max_seconds: float = 60.0) -> Optional[float]:
    """Parse HTTP Retry-After header (seconds or HTTP-date); returns clamped seconds or None."""
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        if secs != secs or secs in (float("inf"), float("-inf")):
            return None
        return max(0.0, min(max_seconds, secs))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt is None:
            return None
        delta = dt.timestamp() - time.time()
        return max(0.0, min(max_seconds, delta))
    except Exception:
        return None


def _is_permanent_os_error(exc: Exception) -> bool:
    return is_permanent_disk_error(exc)


def _is_network_offline_error(exc: Exception) -> bool:
    if isinstance(exc, socket.gaierror):
        return True
    if isinstance(exc, OSError):
        if isinstance(exc, ConnectionRefusedError):
            return False
        if getattr(exc, "errno", None) in _OFFLINE_ERRNOS:
            return True
        if getattr(exc, "winerror", None) in _OFFLINE_WINERRORS:
            return True
    return False


def _resp_content_encoding(headers: Any) -> str:
    if headers is None:
        return "identity"
    raw = str(headers.get("Content-Encoding") or "").strip().lower()
    if not raw or raw == "identity":
        return "identity"
    return raw.split(",", 1)[0].strip()


def _is_unexpected_html_response(
    content_type: Optional[str],
    dest: str,
    source_url: str,
    *,
    existing_bytes: int = 0,
    allow_html: bool = False,
) -> bool:
    """Detect captive portals / login pages / soft-error HTML replacing a binary download or resume."""
    if allow_html or not content_type:
        return False
    mime = str(content_type).split(";", 1)[0].strip().lower()
    if mime not in ("text/html", "application/xhtml+xml"):
        return False
    dest_ext = os.path.splitext(dest)[1].lower()
    url_ext = os.path.splitext(urlparse(source_url).path)[1].lower()
    if dest_ext in _HTML_EXTS or url_ext in _HTML_EXTS:
        return False
    if existing_bytes > 0:
        return True
    return dest_ext in _NON_HTML_EXTS


def _etags_compatible(
    old_etag: Optional[str],
    new_etag: Optional[str],
    *,
    old_lm: Optional[str],
    new_lm: Optional[str],
    total_ok: bool,
) -> bool:
    """Compare ETags with tolerance for weak/per-POP CDN ETags when size and Last-Modified agree."""
    if not old_etag or not new_etag:
        return True
    if old_etag == new_etag:
        return True
    s1 = old_etag.strip()
    s2 = new_etag.strip()
    w1 = s1.startswith("W/")
    w2 = s2.startswith("W/")
    if w1 or w2:
        t1 = s1[2:].strip() if w1 else s1
        t2 = s2[2:].strip() if w2 else s2
        if t1 == t2:
            return True
        if total_ok and old_lm and new_lm and old_lm == new_lm:
            return True
    return False


class _DegradeToSingleStream(Exception):
    """Internal signal to fall back cleanly from multi-segment to single-stream."""


class _SpanStalledError(DownloadError):
    """Raised when a single segment connection stalls while siblings are making progress."""


class _Canceled(Exception):
    pass


class _PermanentHttpError(DownloadError):
    pass


class _RetryableHttpError(DownloadError):
    def __init__(self, msg: str, *, status: int = 0, retry_after: Optional[float] = None):
        super().__init__(msg)
        self.status = status
        self.retry_after = retry_after


def _retry_delay(attempt: int, err: Exception) -> float:
    """Jittered backoff honoring Retry-After and transient HTTP/TLS drops."""
    if isinstance(err, _RetryableHttpError) and err.retry_after is not None:
        return max(0.0, min(err.retry_after, 60.0))
    if isinstance(err, _RetryableHttpError) or type(err).__name__ in _TRANSIENT_NET_ERRORS:
        return min(2.0 * (2 ** attempt), 15.0) + random.uniform(0.0, 0.5)
    return min(0.5 * (attempt + 1), 3.0)


def _split_host(url: str):
    p = urlparse(url)
    scheme = p.scheme or "http"
    host = p.hostname or ""
    port = p.port or (443 if scheme == "https" else 80)
    path = p.path or "/"
    if p.query:
        path += "?" + p.query
    return scheme, host, port, path


def _is_strong_etag(etag: Optional[str]) -> bool:
    return bool(etag is not None and etag and not etag.lstrip().startswith("W/"))


def _parse_content_range(value: str):
    """Parse `bytes START-END/TOTAL`; returns (start, end, total|None)."""
    m = re.match(r"\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*$", value or "", re.I)
    if not m:
        return None
    total = None if m.group(3) == "*" else int(m.group(3))
    return int(m.group(1)), int(m.group(2)), total


def _parse_416_total(value: str) -> Optional[int]:
    """Parse `bytes */TOTAL` from a 416 Content-Range header."""
    m = re.match(r"\s*bytes\s+\*/(\d+)\s*$", value or "", re.I)
    return int(m.group(1)) if m else None


def _effective_chunk(limiter: Optional[RateLimiter], default_chunk: int = CHUNK) -> int:
    """Keep chunk reads small enough that pause/cancel reacts promptly under low limits."""
    if limiter is not None and limiter.rate > 0:
        return max(512, min(default_chunk, limiter.rate // 4 or 512))
    return default_chunk


def _atomic_write_json(path: str, data: dict) -> None:
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        replace_with_retry(tmp, path)
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _abort_if_needed(stop_event, pause_event, release_on_pause: bool) -> None:
    if stop_event is not None and stop_event.is_set():
        raise _Canceled()
    if pause_event is not None and pause_event.is_set():
        if release_on_pause:
            raise DownloadPaused("paused")
        while pause_event.is_set():
            time.sleep(0.05)
            if stop_event is not None and stop_event.is_set():
                raise _Canceled()


def _sleep_interruptible(delay: float, stop_event, pause_event, release_on_pause: bool) -> None:
    end = time.monotonic() + max(0.0, delay)
    while True:
        _abort_if_needed(stop_event, pause_event, release_on_pause)
        rem = end - time.monotonic()
        if rem <= 0:
            return
        if stop_event is not None:
            stop_event.wait(min(0.05, rem))
        else:
            time.sleep(min(0.05, rem))


def _headers_for_url(
    url: str,
    base_headers: Optional[dict],
    auth=None,
    *,
    initial_url: Optional[str] = None,
) -> dict:
    if initial_url is not None and _origin_of(url) != _origin_of(initial_url):
        base = _strip_sensitive_headers(base_headers or {})
    else:
        base = dict(base_headers or {})
    hdrs = auth.headers_for(url, base) if (auth is not None and hasattr(auth, "headers_for")) else base
    low = {k.lower() for k in hdrs}
    if "user-agent" not in low:
        hdrs["User-Agent"] = DEFAULT_USER_AGENT
    if "accept" not in low:
        hdrs["Accept"] = "*/*"
    if "accept-encoding" not in low:
        hdrs["Accept-Encoding"] = "identity"
    return hdrs


def _open_conn(
    scheme: str,
    host: str,
    port: int,
    timeout: int,
    auth=None,
    url: str = "",
    *,
    proxy_mode: str = "system",
    proxy_url: Optional[str] = None,
):
    ssl_ctx = ssl_context_for(auth, url) if auth is not None else None
    explicit_proxy = None
    if auth is not None and hasattr(auth, "proxy_for") and not is_loopback_host(host):
        explicit_proxy = auth.proxy_for(url)
    eff_proxy = resolve_proxy_for(
        url or f"{scheme}://{host}:{port}/",
        explicit_proxy=explicit_proxy,
        proxy_mode=proxy_mode,
        proxy_url=proxy_url,
    )
    allow_fallback = (explicit_proxy is None and (proxy_mode or "system").lower() == "system")
    if scheme == "https":
        return ProxiedHTTPSConnection(
            host, port, timeout=timeout, context=ssl_ctx,
            proxy_url=eff_proxy, allow_direct_fallback=allow_fallback,
        )
    return ProxiedHTTPConnection(
        host, port, timeout=timeout,
        proxy_url=eff_proxy, allow_direct_fallback=allow_fallback,
    )


def _close_conn_now(conn, active_conns=None, conn_lock=None) -> None:
    if conn is None:
        return
    if active_conns is not None and conn_lock is not None:
        with conn_lock:
            active_conns.discard(conn)
    try:
        sock = getattr(conn, "sock", None)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    except Exception:
        pass
    try:
        conn.close()
    except Exception:
        pass


def _extract_redirect_cookies(resp, req_host: str, jar: dict[str, dict[str, str]]) -> None:
    """Capture Set-Cookie headers from redirect hops, scoped safely to issuing host/site."""
    get_all = getattr(resp.headers, "get_all", None)
    raw_list = get_all("Set-Cookie") if callable(get_all) else []
    if not raw_list:
        return
    host_low = (req_host or "").lower().rstrip(".")
    if not host_low:
        return
    site_low = _registrable_site(host_low)
    for raw in raw_list:
        parts = [p.strip() for p in str(raw or "").split(";") if p.strip()]
        if not parts or "=" not in parts[0]:
            continue
        k, v = parts[0].split("=", 1)
        k = k.strip()
        if not k or "\r" in k or "\n" in k or "\r" in v or "\n" in v:
            continue
        target_domain = host_low
        for attr in parts[1:]:
            if attr.lower().startswith("domain="):
                cand = attr.split("=", 1)[1].strip().lstrip(".").lower()
                if cand and (host_low == cand or host_low.endswith("." + cand)) and _registrable_site(cand) == site_low:
                    target_domain = cand
        jar.setdefault(target_domain, {})[k] = v.strip()


def _cookies_for_host(host: str, jar: dict[str, dict[str, str]]) -> str:
    if not jar or not host:
        return ""
    h = host.lower().rstrip(".")
    merged: dict[str, str] = {}
    for dom, pairs in jar.items():
        if h == dom or h.endswith("." + dom):
            merged.update(pairs)
    return "; ".join(f"{k}={v}" for k, v in merged.items())


def _request_with_redirects(
    url: str,
    req_headers_fn,
    timeout: int,
    *,
    method: str = "GET",
    body: Optional[bytes] = None,
    redirect_guard=None,
    auth=None,
    proxy_mode: str = "system",
    proxy_url: Optional[str] = None,
    max_hops: int = 12,
    stop_event=None,
    pause_event=None,
    release_on_pause: bool = False,
    active_conns=None,
    conn_lock=None,
):
    """Open an HTTP(S) GET/POST response, following safe redirects with loop detection & scoped cookies."""
    initial_url = normalize_iri(url)
    cur_url = initial_url
    cur_method = (method or "GET").strip().upper()
    cur_body = body
    seen_urls: set[str] = {cur_url}
    redirect_jar: dict[str, dict[str, str]] = {}
    for _ in range(max_hops + 1):
        _abort_if_needed(stop_event, pause_event, release_on_pause)
        scheme, host, port, path = _split_host(cur_url)
        try:
            hdrs = req_headers_fn(cur_url, initial_url=initial_url)
        except TypeError:
            hdrs = req_headers_fn(cur_url)
        hop_ck = _cookies_for_host(host, redirect_jar)
        if hop_ck:
            existing_ck_key = next((k for k in hdrs if k.lower() == "cookie"), None)
            if existing_ck_key:
                hdrs[existing_ck_key] = f"{hdrs[existing_ck_key]}; {hop_ck}"
            else:
                hdrs["Cookie"] = hop_ck
        if cur_method == "POST" and cur_body is not None:
            low_k = {k.lower() for k in hdrs}
            if "content-type" not in low_k:
                hdrs["Content-Type"] = "application/x-www-form-urlencoded"
            hdrs["Content-Length"] = str(len(cur_body))
        elif cur_method == "GET":
            for k in list(hdrs.keys()):
                if k.lower() in ("content-type", "content-length"):
                    hdrs.pop(k, None)
        conn = _open_conn(
            scheme, host, port, timeout, auth=auth, url=cur_url,
            proxy_mode=proxy_mode, proxy_url=proxy_url,
        )
        if active_conns is not None and conn_lock is not None:
            with conn_lock:
                active_conns.add(conn)
        try:
            conn.request(cur_method, path, body=cur_body if cur_method != "GET" else None, headers=hdrs)
            resp = conn.getresponse()
            if resp.status in _REDIRECT_CODES:
                loc = resp.getheader("Location")
                _extract_redirect_cookies(resp, host, redirect_jar)
                _close_conn_now(conn, active_conns, conn_lock)
                if not loc:
                    raise DownloadError(f"HTTP {resp.status} redirect without Location")
                nxt = normalize_iri(urljoin(cur_url, loc))
                nxt_scheme = _split_host(nxt)[0].lower()
                if nxt_scheme not in ("http", "https"):
                    raise DownloadError(f"blocked redirect scheme: {nxt}")
                if redirect_guard is not None and not redirect_guard(nxt):
                    raise DownloadError(f"blocked redirect: {nxt}")
                if nxt in seen_urls:
                    raise DownloadError(f"redirect loop detected: {nxt}")
                seen_urls.add(nxt)
                # RFC 9110: 301/302/303 downgrade POST -> GET and drop body; 307/308 preserve method & body.
                if resp.status in (301, 302, 303) and cur_method == "POST":
                    cur_method = "GET"
                    cur_body = None
                cur_url = nxt
                continue
            return conn, resp, cur_url
        except Exception:
            _close_conn_now(conn, active_conns, conn_lock)
            raise
    raise DownloadError(f"too many redirects for {url}")


def _split_interval(start: int, end: int, count: int) -> list[list[int]]:
    length = end - start + 1
    if length <= 0 or count <= 0:
        return []
    n = min(count, length)
    step = (length + n - 1) // n
    out = []
    cur = start
    for _ in range(n):
        if cur > end:
            break
        hi = min(end, cur + step - 1)
        out.append([cur, 0, hi])
        cur = hi + 1
    return out


def _coalesce_finished_spans(spans: list[list[int]]) -> list[list[int]]:
    """Merge contiguous completed spans [start, done, end] to keep metadata compact."""
    out: list[list[int]] = []
    for s, done, e in sorted(spans, key=lambda x: x[0]):
        want = e - s + 1
        d = max(0, min(int(done), want))
        finished = (d == want and want > 0)
        if finished and out:
            ps, pd, pe = out[-1]
            p_finished = (pd == (pe - ps + 1) and pe >= ps)
            if p_finished and pe + 1 == s:
                out[-1] = [ps, pd + d, e]
                continue
        out.append([int(s), d, int(e)])
    return out


def _compact_completed_and_rebalance(spans: list[list[int]], total: int, target_conns: int) -> list[list[int]]:
    """Preserve all completed byte ranges, and redistribute remaining gaps across `target_conns`."""
    completed: list[list[int]] = []
    remaining: list[tuple[int, int]] = []
    for s, done, e in sorted(spans, key=lambda x: x[0]):
        want = e - s + 1
        d = max(0, min(done, want))
        if d > 0:
            if completed and completed[-1][2] + 1 == s:
                completed[-1][2] = s + d - 1
                completed[-1][1] = completed[-1][2] - completed[-1][0] + 1
            else:
                completed.append([s, d, s + d - 1])
        if d < want:
            rem_s = s + d
            if remaining and remaining[-1][1] + 1 == rem_s:
                remaining[-1] = (remaining[-1][0], e)
            else:
                remaining.append((rem_s, e))

    rem_total = sum(e - s + 1 for s, e in remaining)
    if rem_total == 0:
        return completed

    min_split = max(CHUNK, 65536)
    max_parts = max(1, min(target_conns, max(1, rem_total // min_split)))
    pending: list[list[int]] = []
    if len(remaining) >= max_parts:
        for gs, ge in remaining:
            pending.append([gs, 0, ge])
    else:
        for idx, (gs, ge) in enumerate(remaining):
            glen = ge - gs + 1
            if idx == len(remaining) - 1:
                alloc = max(1, max_parts - len(pending))
            else:
                alloc = max(1, round(max_parts * (glen / rem_total)))
                alloc = min(alloc, max(1, max_parts - len(pending) - (len(remaining) - idx - 1)))
            pending.extend(_split_interval(gs, ge, alloc))

    return completed + pending


def _validate_v2_spans(raw_spans, total: int, part_size: int) -> Optional[list[list[int]]]:
    if not isinstance(raw_spans, list) or not raw_spans:
        return None
    cleaned = []
    for item in raw_spans:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            return None
        s, done, e = int(item[0]), int(item[1]), int(item[2])
        if s < 0 or e < s or e >= total:
            return None
        want = e - s + 1
        d = max(0, min(done, want))
        if s + d > part_size:
            d = max(0, min(want, part_size - s))
        cleaned.append([s, d, e])
    cleaned.sort(key=lambda x: x[0])
    cursor = 0
    for s, _d, e in cleaned:
        if s != cursor:
            return None
        cursor = e + 1
    if cursor != total:
        return None
    return cleaned


def _verify_span_coverage(spans: list[list[int]], total: int) -> None:
    """Verify completed spans cover [0, total - 1] contiguously with no gaps or overlaps."""
    if total <= 0:
        return
    if not spans:
        raise DownloadError("internal span invariant failed: no spans recorded")
    ordered = sorted((int(s), int(done), int(e)) for s, done, e in spans)
    expected_start = 0
    for s, done, e in ordered:
        if s != expected_start:
            raise DownloadError(f"internal span invariant failed: gap or overlap at byte {expected_start} (got {s})")
        span_len = e - s + 1
        if span_len <= 0 or done != span_len:
            raise DownloadError(f"internal span invariant failed: span {s}-{e} incomplete ({done}/{span_len} bytes)")
        expected_start = e + 1
    if expected_start != total:
        raise DownloadError(f"internal span invariant failed: covered {expected_start} bytes, expected {total}")


def _select_steal_target(
    spans: list[list[int]],
    span_active: list[bool],
    span_speed: list[float],
    span_started_at: list[float],
    span_bytes_session: list[int],
    min_split: int,
    now_ts: float,
) -> int:
    """Pick the active splittable span with the highest estimated remaining time (ETA)."""
    candidates: list[tuple[int, int, Optional[float]]] = []
    measured_speeds: list[float] = []
    for idx, (s, done, e) in enumerate(spans):
        if not span_active[idx]:
            continue
        rem = (e - (s + done) + 1)
        if rem < min_split:
            continue
        elapsed = max(0.0, now_ts - span_started_at[idx]) if span_started_at[idx] > 0.0 else 0.0
        spd = span_speed[idx]
        if elapsed >= 0.15 and span_bytes_session[idx] > 0 and spd > 0.0:
            measured_speeds.append(spd)
            candidates.append((idx, rem, spd))
        else:
            candidates.append((idx, rem, None))
    if not candidates:
        return -1
    if not measured_speeds:
        return max(candidates, key=lambda item: item[1])[0]
    fallback_speed = sum(measured_speeds) / len(measured_speeds)
    best_idx = -1
    best_eta = -1.0
    best_rem = -1
    for idx, rem, cand_spd in candidates:
        eff_spd = cand_spd if cand_spd is not None else fallback_speed
        eta = float(rem) / max(1.0, eff_spd)
        if eta > best_eta or (eta == best_eta and rem > best_rem):
            best_eta = eta
            best_rem = rem
            best_idx = idx
    return best_idx


def _write_all_at(fp, offset: int, data: bytes) -> None:
    fp.seek(offset)
    mv = memoryview(data)
    sent = 0
    while sent < len(mv):
        n = fp.write(mv[sent:])
        if not n:
            raise OSError("short write to .part file")
        sent += n


def _choose_split_offset(
    span_cursor: int,
    span_end: int,
    *,
    total: int,
    allocated_bytes: Optional[int],
    min_split: int,
    prealloc_window: int = PREALLOC_WINDOW_BYTES,
    prealloc_headroom: int = PREALLOC_HEADROOM_BYTES,
) -> Optional[int]:
    """Choose a byte offset to split `[span_cursor, span_end]` cleanly.

    When background preallocation is still running (`allocated_bytes < total`):
    - On large files (`total >= prealloc_headroom`), wait until at least `prealloc_headroom`
      bytes are allocated ahead of `span_cursor`, and cap the split offset to
      `allocated_bytes - prealloc_window` so new segments stay safely behind the frontier.
    - Once preallocation finishes (`allocated_bytes >= total`) or is inactive (`None`),
      split at the midpoint.
    """
    rem = span_end - span_cursor + 1
    if rem < max(2, min_split):
        return None
    midpoint = span_cursor + rem // 2
    if allocated_bytes is None or allocated_bytes >= total:
        return midpoint if span_cursor < midpoint <= span_end else None
    if total >= prealloc_headroom:
        if allocated_bytes < span_cursor + prealloc_headroom:
            return None
        capped = min(midpoint, allocated_bytes - prealloc_window)
    else:
        capped = min(midpoint, allocated_bytes)
    if capped <= span_cursor or capped > span_end:
        return None
    if (capped - span_cursor) < min_split or (span_end - capped + 1) < min_split:
        return None
    return capped


def _acquire_primary_lease(governor, url: str, *, job_id: Optional[str], stop_event, pause_event, release_on_pause: bool):
    if governor is None:
        return None
    _scheme, host, port, _path = _split_host(url)
    lease = governor.acquire(
        host, port, job_id=job_id,
        stop_event=stop_event, pause_event=pause_event,
        release_on_pause=release_on_pause,
    )
    if lease is None:
        _abort_if_needed(stop_event, pause_event, release_on_pause)
    return lease


def _try_acquire_secondary_lease(governor, url: str, *, job_id: Optional[str]):
    if governor is None:
        return None
    _scheme, host, port, _path = _split_host(url)
    return governor.try_acquire(host, port, job_id=job_id)


def _release_lease(lease) -> None:
    if lease is not None:
        try:
            lease.release()
        except Exception:
            pass


class HttpEngine:
    name = "http"

    def download(
        self,
        url: str,
        dest: str,
        *,
        connections: int = 4,
        speed_limit: int = 0,
        retries: int = 3,
        headers: Optional[dict] = None,
        progress=None,
        stop_event=None,
        pause_event=None,
        checksum_type: str = "sha256",
        checksum: Optional[str] = None,
        timeout: int = 30,
        redirect_guard=None,
        domain_limiter=None,
        auth=None,
        limiter: Optional[RateLimiter] = None,
        proxy_mode: str = "system",
        proxy_url: Optional[str] = None,
        probe_info: Optional[ProbeInfo] = None,
        release_on_pause: bool = False,
        on_probe=None,
        on_retry=None,
        max_bytes: Optional[int] = None,
        byte_budget_check=None,
        connection_governor=None,
        job_id: Optional[str] = None,
        method: str = "GET",
        post_data: Optional[bytes | str] = None,
        browser_headers: bool = False,
        mirrors: Optional[list[str]] = None,
        on_telemetry=None,
        allow_url_change: bool = False,
        allow_html: bool = False,
        network_wait_seconds: float = 90.0,
        stall_timeout: float = 18.0,
    ) -> str:
        if checksum:
            validate_checksum_type(checksum_type)
        dest = os.path.abspath(dest)
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        source_url = normalize_iri(url)
        base_headers = dict(headers or {})
        if browser_headers:
            base_headers = build_browser_headers(source_url, existing=base_headers)
        req_method = (method or "GET").strip().upper()
        req_body: Optional[bytes] = None
        if post_data is not None:
            req_body = post_data.encode("utf-8") if isinstance(post_data, str) else bytes(post_data)
            if req_method == "GET":
                req_method = "POST"
        if req_method not in ("GET", "POST"):
            raise DownloadError(f"unsupported HTTP method: {req_method}")

        parts_dir = dest + ".opendl-parts"
        meta_path = dest + ".opendl"
        part_path = dest + ".part"

        def _push_telemetry(snap: dict[str, Any]) -> None:
            if on_telemetry is not None:
                try:
                    on_telemetry(snap)
                except Exception:
                    pass

        warm_stream = None
        if req_method == "POST":
            # POST endpoints return dynamic streams and must not be HEAD-probed or replayed across segments.
            info = ProbeInfo(url=source_url, final_url=source_url, size=-1, supports_ranges=False)
        elif probe_info is not None:
            info = probe_info
        elif not os.path.exists(part_path):
            # Warm probe-to-download handoff: open a single live GET (Range: bytes=0-) so
            # single-use signed URLs succeed in 1 GET and Section 0 avoids a duplicate round-trip.
            w_conn = None
            w_lease = None
            try:
                w_lease = _acquire_primary_lease(
                    connection_governor, source_url, job_id=job_id,
                    stop_event=stop_event, pause_event=pause_event,
                    release_on_pause=release_on_pause,
                )

                def _warm_hdrs(u: str, *, initial_url: Optional[str] = None) -> dict:
                    h = _headers_for_url(u, base_headers, auth=auth, initial_url=initial_url or source_url)
                    h["Range"] = "bytes=0-"
                    return h

                w_conn, w_resp, w_url = _request_with_redirects(
                    source_url, _warm_hdrs, timeout,
                    redirect_guard=redirect_guard, auth=auth,
                    proxy_mode=proxy_mode, proxy_url=proxy_url,
                    stop_event=stop_event, pause_event=pause_event,
                    release_on_pause=release_on_pause,
                )
                if w_resp.status in _PERMANENT_HTTP_ERRORS:
                    _close_conn_now(w_conn)
                    _release_lease(w_lease)
                    raise _PermanentHttpError(f"HTTP {w_resp.status}")
                if w_resp.status == 416:
                    r416 = _parse_416_total(w_resp.headers.get("Content-Range", ""))
                    h416 = w_resp.headers
                    _close_conn_now(w_conn)
                    _release_lease(w_lease)
                    if r416 == 0:
                        info = ProbeInfo(
                            url=source_url,
                            final_url=w_url,
                            size=0,
                            supports_ranges=True,
                            content_type=h416.get("Content-Type"),
                            etag=h416.get("ETag"),
                            last_modified=h416.get("Last-Modified"),
                            filename=_filename_from_headers(h416, w_url),
                        )
                    else:
                        info = probe(
                            source_url, headers=base_headers, timeout=timeout,
                            redirect_guard=redirect_guard, auth=auth,
                            proxy_mode=proxy_mode, proxy_url=proxy_url,
                            retries=min(2, max(0, int(retries))),
                        )
                elif w_resp.status in (200, 206):
                    h = w_resp.headers
                    w_enc = _resp_content_encoding(h)
                    w_info = ProbeInfo(
                        url=source_url,
                        final_url=w_url,
                        content_type=h.get("Content-Type"),
                        etag=h.get("ETag"),
                        last_modified=h.get("Last-Modified"),
                        filename=_filename_from_headers(h, w_url),
                    )
                    if _is_unexpected_html_response(w_info.content_type, dest, source_url, existing_bytes=0, allow_html=allow_html):
                        _close_conn_now(w_conn)
                        _release_lease(w_lease)
                        raise _PermanentHttpError(
                            "server returned an unexpected HTML page instead of the requested file "
                            "(possible login page, captive portal, or expired link)"
                        )
                    if w_enc != "identity":
                        # Compressed wire payload: must stream through single-stream decompressor, never Range-split.
                        w_info.size = -1
                        w_info.supports_ranges = False
                        info = w_info
                        warm_stream = (w_conn, w_resp, w_url, w_lease)
                    elif w_resp.status == 206:
                        cr = _parse_content_range(h.get("Content-Range", ""))
                        if cr and cr[0] == 0:
                            if cr[2] is not None:
                                w_info.size = cr[2]
                            w_info.supports_ranges = True
                            info = w_info
                            warm_stream = (w_conn, w_resp, w_url, w_lease)
                        else:
                            _close_conn_now(w_conn)
                            _release_lease(w_lease)
                            info = probe(
                                source_url, headers=base_headers, timeout=timeout,
                                redirect_guard=redirect_guard, auth=auth,
                                proxy_mode=proxy_mode, proxy_url=proxy_url,
                                retries=min(2, max(0, int(retries))),
                            )
                    else:
                        cl = h.get("Content-Length")
                        if cl and cl.isdigit():
                            w_info.size = int(cl)
                        w_info.supports_ranges = (h.get("Accept-Ranges") or "").lower() == "bytes"
                        info = w_info
                        warm_stream = (w_conn, w_resp, w_url, w_lease)
                else:
                    _close_conn_now(w_conn)
                    _release_lease(w_lease)
                    info = probe(
                        source_url, headers=base_headers, timeout=timeout,
                        redirect_guard=redirect_guard, auth=auth,
                        proxy_mode=proxy_mode, proxy_url=proxy_url,
                        retries=min(2, max(0, int(retries))),
                    )
            except (_Canceled, DownloadPaused, _PermanentHttpError):
                _close_conn_now(w_conn)
                _release_lease(w_lease)
                raise
            except DownloadError as exc:
                _close_conn_now(w_conn)
                _release_lease(w_lease)
                if "blocked redirect" in str(exc) or "redirect loop" in str(exc):
                    raise
                info = probe(
                    source_url, headers=base_headers, timeout=timeout,
                    redirect_guard=redirect_guard, auth=auth,
                    proxy_mode=proxy_mode, proxy_url=proxy_url,
                    retries=min(2, max(0, int(retries))),
                )
            except Exception:
                _close_conn_now(w_conn)
                _release_lease(w_lease)
                info = probe(
                    source_url, headers=base_headers, timeout=timeout,
                    redirect_guard=redirect_guard, auth=auth,
                    proxy_mode=proxy_mode, proxy_url=proxy_url,
                    retries=min(2, max(0, int(retries))),
                )
        else:
            info = probe(
                source_url, headers=base_headers, timeout=timeout,
                redirect_guard=redirect_guard, auth=auth,
                proxy_mode=proxy_mode, proxy_url=proxy_url,
                retries=min(2, max(0, int(retries))),
            )

        def _drop_warm():
            nonlocal warm_stream
            if warm_stream is not None:
                _close_conn_now(warm_stream[0])
                _release_lease(warm_stream[3])
                warm_stream = None

        try:
            if info.blocked_redirect:
                raise DownloadError(f"blocked redirect: {info.blocked_redirect}")
            if stop_event is not None and stop_event.is_set():
                raise DownloadError("canceled")
            if release_on_pause and pause_event is not None and pause_event.is_set():
                raise DownloadPaused("paused")
            if on_probe is not None:
                try:
                    on_probe(info)
                except Exception:
                    pass
            transfer_url = normalize_iri(info.final_url or source_url)
            known_total = info.size if info.size >= 0 else None
            total = known_total or 0
            if max_bytes is not None and max_bytes > 0 and known_total is not None and known_total > max_bytes:
                raise DownloadError(f"download size {known_total} exceeds policy limit {max_bytes} bytes")
            if byte_budget_check is not None:
                byte_budget_check(known_total or 0, 0)
            existing_part = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            if _is_unexpected_html_response(
                info.content_type, dest, source_url,
                existing_bytes=existing_part, allow_html=allow_html,
            ):
                raise _PermanentHttpError(
                    "server returned an unexpected HTML page instead of the requested file "
                    "(possible login page, captive portal, or expired link); existing partial data was preserved"
                )
            need_space = max(0, (known_total or 0) - existing_part)
            ok_space, space_err = check_disk_space_and_writable(
                os.path.dirname(dest) or ".",
                required_bytes=need_space,
            )
            if not ok_space:
                raise _PermanentHttpError(space_err or "destination directory unavailable")
            connections = max(1, int(connections))
            limiter = limiter or RateLimiter(speed_limit)
            max_attempts = 1 + max(0, int(retries))
        except Exception:
            _drop_warm()
            raise

        def canceled() -> bool:
            return stop_event is not None and stop_event.is_set()

        def paused() -> bool:
            return release_on_pause and pause_event is not None and pause_event.is_set()

        # Genuine confirmed zero-byte file (Content-Length: 0 or 416 bytes */0)
        if known_total == 0:
            _drop_warm()
            with open(part_path, "wb"):
                pass
            if checksum:
                got_hash = file_checksum(part_path, checksum_type)
                if got_hash.lower() != checksum.lower():
                    qpath = quarantine_file(part_path, dest, actual_hash=got_hash)
                    raise ChecksumMismatchError(
                        f"checksum mismatch ({checksum_type}): got {got_hash}, expected {checksum}; quarantined at {qpath}",
                        quarantine_path=qpath,
                        checksum_type=checksum_type,
                        actual=got_hash,
                        expected=checksum,
                    )
            replace_with_retry(part_path, dest)
            for p in (meta_path,):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            if progress:
                progress(0, 0)
            _push_telemetry(make_transfer_snapshot(
                mode="single", total=0, downloaded=0, allocated_bytes=0,
                max_connections=connections, active_connections=0,
                supports_ranges=info.supports_ranges, spans=[], connections=[],
            ))
            return dest

        decompressed_stream = False
        degraded_from_multi = False

        # ---------- multi-segment FDM-style pre-allocated .part + lazy speculative ramp-up ----------
        def _run_multi_path() -> None:
            nonlocal warm_stream, total, known_total
            old = None
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    old = json.load(f)
            except (OSError, ValueError):
                old = None

            old_url = old.get("url") if isinstance(old, dict) else None
            old_total = int(old.get("total") or 0) if isinstance(old, dict) else 0
            old_etag = old.get("etag") if isinstance(old, dict) else None
            old_lm = old.get("last_modified") if isinstance(old, dict) else None
            url_ok = (old_url in (source_url, transfer_url)) or (allow_url_change and old_total == total and total > 0)
            total_ok = (old_total == 0 or old_total == total)
            etag_ok = _etags_compatible(old_etag, info.etag, old_lm=old_lm, new_lm=info.last_modified, total_ok=total_ok)
            lm_ok = (not info.last_modified or not old_lm or old_lm == info.last_modified)
            compatible = (old is not None and url_ok and total_ok and etag_ok and lm_ok)

            spans: Optional[list[list[int]]] = None
            if compatible and isinstance(old, dict) and os.path.isfile(part_path):
                part_size = os.path.getsize(part_path)
                if old.get("version") == 2:
                    v2 = _validate_v2_spans(old.get("spans"), total, part_size)
                    if v2 is not None:
                        spans = _compact_completed_and_rebalance(v2, total, connections)
                elif 0 < part_size <= total:
                    done_span = [[0, part_size, part_size - 1]]
                    if part_size < total:
                        spans = done_span + [[part_size, 0, total - 1]]
                    else:
                        spans = done_span

            if spans is None:
                for p in (part_path, meta_path):
                    try:
                        if os.path.exists(p):
                            os.remove(p)
                    except OSError:
                        pass
                shutil.rmtree(parts_dir, ignore_errors=True)
                # Fresh download starts with 1 span and ramps up speculatively 1 -> 2 -> ... -> N.
                spans = [[0, 0, total - 1]]
            elif os.path.isdir(parts_dir):
                shutil.rmtree(parts_dir, ignore_errors=True)

            # Warm stream is valid for a fresh span starting at offset 0 with HTTP 206 (or 200 when server supports Range).
            if warm_stream is not None:
                if not (
                    len(spans) == 1
                    and spans[0][0] == 0
                    and spans[0][1] == 0
                    and warm_stream[1].status in (200, 206)
                ):
                    _drop_warm()

            span_lock = threading.Lock()
            meta_save_lock = threading.Lock()
            conn_lock = threading.Lock()
            mirror_lock = threading.Lock()
            active_conns: set = set()
            span_active = [False] * len(spans)
            span_speed: list[float] = [0.0] * len(spans)
            span_started_at: list[float] = [0.0] * len(spans)
            span_last_progress_at: list[float] = [0.0] * len(spans)
            span_bytes_session: list[int] = [0] * len(spans)
            span_state: list[str] = ["done" if sp[1] >= (sp[2] - sp[0] + 1) else "idle" for sp in spans]
            span_host: list[str] = [_split_host(transfer_url)[1]] * len(spans)
            span_retries: list[int] = [0] * len(spans)
            span_note: list[str] = [""] * len(spans)
            span_conn_obj: list[Any] = [None] * len(spans)
            spec_failures = [0]
            ramp_backoff_until = [0.0]
            last_meta_flush = [time.monotonic()]
            last_tele_emit = [0.0]
            last_ramp_probe = [0.0]
            net_wait_used = [0.0]
            waiting_net_flag = [False]
            ramp_reason: list[Optional[str]] = [None]

            # Parallel multi-mirror pool: validate optional mirrors (size + Range + ETag/checksum safety).
            mirror_pool: list[dict] = [{
                "url": transfer_url,
                "etag": info.etag,
                "last_modified": info.last_modified,
                "active": 0,
                "errors": 0,
                "dead": False,
            }]
            if mirrors:
                seen_m = {source_url, transfer_url}
                for murl in mirrors:
                    if not murl or murl in seen_m:
                        continue
                    seen_m.add(murl)
                    if redirect_guard is not None and not redirect_guard(murl):
                        continue
                    try:
                        mp = probe(
                            murl, headers=base_headers, timeout=min(timeout, 15),
                            redirect_guard=redirect_guard, auth=auth,
                            proxy_mode=proxy_mode, proxy_url=proxy_url,
                            retries=0,
                        )
                    except Exception:
                        continue
                    if mp.blocked_redirect or not mp.supports_ranges or mp.size != total:
                        continue
                    if (
                        not checksum
                        and _is_strong_etag(info.etag)
                        and _is_strong_etag(mp.etag)
                        and mp.etag != info.etag
                    ):
                        continue
                    mirror_pool.append({
                        "url": mp.final_url or murl,
                        "etag": mp.etag,
                        "last_modified": mp.last_modified,
                        "active": 0,
                        "errors": 0,
                        "dead": False,
                    })

            def _pick_mirror() -> dict:
                with mirror_lock:
                    alive = [m for m in mirror_pool if not m["dead"]]
                    cand_list = alive if alive else mirror_pool
                    best = min(cand_list, key=lambda m: (m["errors"], m["active"]))
                    best["active"] += 1
                    return best

            def _mark_mirror_done(entry: Optional[dict], *, failed: bool = False) -> None:
                if entry is None:
                    return
                with mirror_lock:
                    entry["active"] = max(0, entry["active"] - 1)
                    if failed:
                        entry["errors"] += 1
                        if entry["errors"] >= 2 and sum(1 for m in mirror_pool if not m["dead"]) > 1:
                            entry["dead"] = True

            def _emit_multi_telemetry(writer_ref: Optional[AsyncFileWriter], *, force: bool = False, state_note: Optional[str] = None) -> None:
                if on_telemetry is None:
                    return
                now_t = time.monotonic()
                if not force and (now_t - last_tele_emit[0]) < 0.15:
                    return
                last_tele_emit[0] = now_t
                alloc_b = writer_ref.allocated_bytes if writer_ref is not None else 0
                with span_lock:
                    spans_copy: list[list[Any]] = []
                    conn_rows: list[dict[str, Any]] = []
                    act_cnt = 0
                    for idx_i, (s_i, d_i, e_i) in enumerate(spans):
                        st_i = span_state[idx_i]
                        spans_copy.append([s_i, d_i, e_i, st_i, idx_i + 1])
                        if span_active[idx_i]:
                            act_cnt += 1
                        if span_active[idx_i] or st_i in ("downloading", "connecting", "retrying", "done"):
                            conn_rows.append({
                                "id": idx_i + 1,
                                "state": st_i,
                                "start": s_i,
                                "end": e_i,
                                "downloaded": d_i,
                                "total": max(0, e_i - s_i + 1),
                                "speed": round(span_speed[idx_i], 1) if span_active[idx_i] else 0.0,
                                "host": span_host[idx_i],
                                "retries": span_retries[idx_i],
                                "note": span_note[idx_i],
                            })
                    dl_now = counter[0]
                    w_net = waiting_net_flag[0]
                    r_note = ramp_reason[0]
                _push_telemetry(make_transfer_snapshot(
                    mode="multi",
                    total=total,
                    downloaded=dl_now,
                    allocated_bytes=alloc_b,
                    max_connections=connections,
                    active_connections=act_cnt,
                    supports_ranges=True,
                    single_reason=r_note,
                    spans=spans_copy,
                    connections=conn_rows,
                    state_note=state_note or ("Network offline — waiting to reconnect…" if w_net else None),
                    waiting_network=w_net,
                ))

            def _snapshot_meta(flush_writer: Optional[AsyncFileWriter] = None, force: bool = False):
                now = time.monotonic()
                if not force and now - last_meta_flush[0] < 0.5:
                    return
                with meta_save_lock:
                    if not force and time.monotonic() - last_meta_flush[0] < 0.5:
                        return
                    # P0 data-safety: NEVER write .opendl claiming RAM spans are on disk if flush fails!
                    if flush_writer is not None:
                        try:
                            flush_writer.flush()
                        except Exception as flush_exc:
                            if _is_permanent_os_error(flush_exc):
                                raise _PermanentHttpError(str(flush_exc)) from flush_exc
                            return
                    with span_lock:
                        snap = {
                            "version": 2,
                            "mode": "multi",
                            "supports_ranges": True,
                            "url": source_url,
                            "final_url": transfer_url,
                            "total": total,
                            "etag": info.etag,
                            "last_modified": info.last_modified,
                            "spans": _coalesce_finished_spans([list(sp) for sp in spans]),
                        }
                    _atomic_write_json(meta_path, snap)
                    last_meta_flush[0] = time.monotonic()

            done_initial = sum(sp[1] for sp in spans)
            counter = [done_initial]
            if progress:
                progress(counter[0], total)

            existed = os.path.exists(part_path)
            try:
                writer = AsyncFileWriter(
                    part_path,
                    target_size=total,
                    preallocate=(not existed and total > 0),
                    truncate=(not existed),
                )
            except Exception:
                _drop_warm()
                raise
            _snapshot_meta(writer, force=True)

            done_ev = threading.Event()
            fail_ev = threading.Event()
            degrade_ev = threading.Event()
            errors: list[Exception] = []
            min_split = MIN_SPLIT_BYTES if total >= 2 * 1024 * 1024 else max(CHUNK, min(MIN_SPLIT_BYTES, total // max(2, connections * 2)))
            ramp_state = {"creating": False, "halted": False, "active_threads": 0}
            threads: list[threading.Thread] = []
            threads_lock = threading.Lock()
            eff_stall_sec = max(0.0, float(stall_timeout))

            def _abort_watcher():
                last_stall_chk = time.monotonic()
                while not done_ev.wait(0.06):
                    if canceled() or paused() or fail_ev.is_set() or degrade_ev.is_set():
                        with conn_lock:
                            conns_snap = list(active_conns)
                        for c in conns_snap:
                            _close_conn_now(c, active_conns, conn_lock)
                        continue
                    now_w = time.monotonic()
                    if eff_stall_sec > 0.0 and (now_w - last_stall_chk) >= 0.5:
                        last_stall_chk = now_w
                        stalled_conns: list[Any] = []
                        with span_lock:
                            fast_sibling = any(
                                span_active[i] and span_state[i] == "downloading" and span_speed[i] >= 32768.0
                                for i in range(len(spans))
                            )
                            for i in range(len(spans)):
                                if not span_active[i] or span_state[i] != "downloading":
                                    continue
                                lp = span_last_progress_at[i]
                                if lp <= 0.0:
                                    continue
                                idle_for = now_w - lp
                                slow_tail = (
                                    fast_sibling
                                    and (now_w - span_started_at[i]) >= eff_stall_sec
                                    and span_speed[i] < 1024.0
                                )
                                if idle_for >= eff_stall_sec or slow_tail:
                                    c_obj = span_conn_obj[i]
                                    if c_obj is not None:
                                        span_note[i] = "stalled — reconnecting"
                                        span_conn_obj[i] = None
                                        stalled_conns.append(c_obj)
                        for c_obj in stalled_conns:
                            _close_conn_now(c_obj, active_conns, conn_lock)

            watcher = threading.Thread(target=_abort_watcher, daemon=True)
            watcher.start()

            eff_stop = stop_event
            if release_on_pause and pause_event is not None:
                class _PauseOrStop:
                    def is_set(self):
                        return (stop_event is not None and stop_event.is_set()) or pause_event.is_set() or fail_ev.is_set()
                    def wait(self, t=0):
                        time.sleep(min(0.05, t))
                eff_stop = _PauseOrStop()

            def _stream_span_response(idx: int, resp, active_url: str, cur_start: int, re_end: int) -> int:
                resp_read = 0
                now_start = time.monotonic()
                with span_lock:
                    span_started_at[idx] = now_start
                    span_last_progress_at[idx] = now_start
                    span_bytes_session[idx] = 0
                    span_state[idx] = "downloading"
                    span_host[idx] = _split_host(active_url)[1]
                    span_note[idx] = ""
                _emit_multi_telemetry(writer, force=True)
                while True:
                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                    if fail_ev.is_set() or degrade_ev.is_set():
                        return resp_read
                    with span_lock:
                        s, done, e = spans[idx]
                        cur = s + done
                        remaining = min(e, re_end) - cur + 1
                    if remaining <= 0:
                        break
                    read_sz = min(_effective_chunk(limiter, CHUNK), remaining)
                    block = resp.read(read_sz)
                    if not block:
                        break
                    with span_lock:
                        s, done, e = spans[idx]
                        cur = s + done
                        rem_now = max(0, min(e, re_end) - cur + 1)
                        # Over-read trimming: if parent was compacted while read was in flight, trim excess cleanly.
                        take = block[:rem_now] if len(block) > rem_now else block
                    if not take:
                        break
                    try:
                        writer.write(cur, take, stop_event=eff_stop)
                    except InterruptedError:
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        if fail_ev.is_set():
                            return resp_read
                        raise _Canceled()
                    now_b = time.monotonic()
                    with span_lock:
                        spans[idx][1] += len(take)
                        counter[0] += len(take)
                        cur_total_done = counter[0]
                        span_bytes_session[idx] += len(take)
                        span_last_progress_at[idx] = now_b
                        dt_s = max(0.0, now_b - span_started_at[idx])
                        if dt_s >= 0.05:
                            inst_spd = float(span_bytes_session[idx]) / dt_s
                            prev_spd = span_speed[idx]
                            span_speed[idx] = inst_spd if prev_spd <= 0.0 else (0.6 * prev_spd + 0.4 * inst_spd)
                    if max_bytes is not None and max_bytes > 0 and cur_total_done > max_bytes:
                        raise _PermanentHttpError(
                            f"download exceeded policy limit of {max_bytes} bytes"
                        )
                    if byte_budget_check is not None:
                        byte_budget_check(cur_total_done, len(take))
                    resp_read += len(take)
                    _snapshot_meta(writer, force=False)
                    _emit_multi_telemetry(writer, force=False)
                    if (
                        ramp_state["active_threads"] < connections
                        and not ramp_state["creating"]
                        and not ramp_state["halted"]
                    ):
                        now_r = time.monotonic()
                        if now_r >= ramp_backoff_until[0] and now_r - last_ramp_probe[0] >= 0.04:
                            last_ramp_probe[0] = now_r
                            _maybe_spawn_speculative()
                    if limiter.acquire(len(take), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        if fail_ev.is_set():
                            return resp_read
                        raise _Canceled()
                    if domain_limiter is not None:
                        if domain_limiter.acquire(active_url, len(take), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                            _abort_if_needed(stop_event, pause_event, release_on_pause)
                            if fail_ev.is_set():
                                return resp_read
                            raise _Canceled()
                    if progress:
                        progress(cur_total_done, total)
                return resp_read

            def _validate_206_response(resp, expected_start: int, *, expected_lm: Optional[str] = None, allow_200_at_zero: bool = False):
                if resp.status == 200:
                    if allow_200_at_zero and expected_start == 0:
                        return 0, total - 1, total
                    raise DownloadError("server ignored Range request (HTTP 200)")
                if resp.status in _PERMANENT_HTTP_ERRORS:
                    raise _PermanentHttpError(f"HTTP {resp.status} for range {expected_start}-")
                if resp.status in _TRANSIENT_HTTP_ERRORS:
                    ra = _parse_retry_after(resp.headers.get("Retry-After"))
                    raise _RetryableHttpError(
                        f"HTTP {resp.status} for range {expected_start}-",
                        status=resp.status,
                        retry_after=ra,
                    )
                if resp.status != 206:
                    raise DownloadError(f"HTTP {resp.status} for range {expected_start}-")
                cr = _parse_content_range(resp.headers.get("Content-Range", ""))
                if not cr:
                    raise DownloadError("206 response without a valid Content-Range")
                rs, re_end, rtotal = cr
                if rs != expected_start:
                    raise DownloadError(f"Content-Range starts at {rs}, expected {expected_start}")
                if re_end < expected_start:
                    raise DownloadError(f"invalid Content-Range end {re_end} < start {expected_start}")
                if total and rtotal is not None and rtotal != total:
                    raise DownloadError(f"remote size changed: {rtotal} != {total}")
                r_lm = resp.headers.get("Last-Modified")
                ref_lm = expected_lm if expected_lm is not None else info.last_modified
                if ref_lm and r_lm and r_lm != ref_lm:
                    raise DownloadError(f"remote Last-Modified changed: {r_lm!r} != {ref_lm!r}")
                return rs, re_end, rtotal

            def _download_span(idx: int, preopened=None) -> None:
                last_err = None
                attempt = 0
                triggered_ramp = False
                while attempt < max_attempts:
                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                    if fail_ev.is_set() or degrade_ev.is_set():
                        return
                    with span_lock:
                        s, done, e = spans[idx]
                        cur_start = s + done
                        cur_end = e
                        span_state[idx] = "connecting"
                    if cur_start > cur_end:
                        with span_lock:
                            span_state[idx] = "done"
                        return
                    _emit_multi_telemetry(writer, force=False)
                    conn = None
                    lease = None
                    m_entry = None
                    m_failed = False
                    was_preopened = preopened is not None
                    try:
                        if preopened is not None:
                            conn, resp, active_url, lease = preopened
                            preopened = None
                            m_entry = mirror_pool[0]
                            with mirror_lock:
                                m_entry["active"] += 1
                            with conn_lock:
                                active_conns.add(conn)
                        else:
                            m_entry = _pick_mirror()
                            m_url = m_entry["url"]
                            strong_if_range = m_entry["etag"] if _is_strong_etag(m_entry["etag"]) else None
                            lease = _acquire_primary_lease(
                                connection_governor, m_url, job_id=job_id,
                                stop_event=stop_event, pause_event=pause_event,
                                release_on_pause=release_on_pause,
                            )

                            def _make_hdrs(
                                u: str,
                                *,
                                initial_url: Optional[str] = None,
                                _start: int = cur_start,
                                _ir: Optional[str] = strong_if_range,
                                _src: str = m_url,
                            ) -> dict:
                                h = _headers_for_url(u, base_headers, auth=auth, initial_url=initial_url or _src)
                                h["Range"] = f"bytes={_start}-"
                                if _ir:
                                    h["If-Range"] = _ir
                                return h

                            conn, resp, active_url = _request_with_redirects(
                                m_url, _make_hdrs, timeout,
                                redirect_guard=redirect_guard, auth=auth,
                                proxy_mode=proxy_mode, proxy_url=proxy_url,
                                stop_event=stop_event, pause_event=pause_event,
                                release_on_pause=release_on_pause,
                                active_conns=active_conns, conn_lock=conn_lock,
                            )
                        with span_lock:
                            span_conn_obj[idx] = conn
                            waiting_net_flag[0] = False
                        if _is_unexpected_html_response(
                            resp.headers.get("Content-Type"), dest, source_url,
                            existing_bytes=max(done_initial, counter[0]), allow_html=allow_html,
                        ):
                            raise _PermanentHttpError(
                                "server returned an unexpected HTML page instead of the requested file "
                                "(possible login page, captive portal, or expired link); existing partial data was preserved"
                            )
                        if resp.status == 200 and not was_preopened and idx == 0 and counter[0] == 0:
                            # Server advertised Range on HEAD/probe but returned 200 OK on Range GET: degrade cleanly!
                            degrade_ev.set()
                            raise _DegradeToSingleStream()
                        _rs, re_end, _rtotal = _validate_206_response(
                            resp, cur_start,
                            expected_lm=(m_entry["last_modified"] if m_entry else info.last_modified),
                            allow_200_at_zero=was_preopened,
                        )
                        if not triggered_ramp:
                            triggered_ramp = True
                            _maybe_spawn_speculative()

                        resp_read = _stream_span_response(idx, resp, active_url, cur_start, re_end)
                        with span_lock:
                            s, done, e = spans[idx]
                            cur_after = s + done
                            left = (e - s + 1) - done
                        if left <= 0:
                            with span_lock:
                                span_state[idx] = "done"
                                span_speed[idx] = 0.0
                            _emit_multi_telemetry(writer, force=True)
                            return
                        unread = getattr(resp, "length", None)
                        if resp_read > 0 and cur_after == re_end + 1 and re_end < e and unread in (None, 0):
                            # Server capped 206 response below span end `e`; request next slice cleanly.
                            continue
                        raise DownloadError(f"short range body: {left} bytes missing for {cur_start}-{e}")
                    except (_Canceled, DownloadPaused, _PermanentHttpError, _DegradeToSingleStream):
                        raise
                    except Exception as e:  # noqa
                        m_failed = True
                        if _is_permanent_os_error(e):
                            raise _PermanentHttpError(str(e)) from e
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        if fail_ev.is_set() or degrade_ev.is_set():
                            return
                        last_err = e
                        # Network offline / laptop wake recovery without burning retry budget
                        if retries > 0 and _is_network_offline_error(e) and network_wait_seconds > 0.0:
                            wait_step = 4.0
                            with span_lock:
                                can_wait = net_wait_used[0] < network_wait_seconds
                                if can_wait:
                                    net_wait_used[0] += wait_step
                                    waiting_net_flag[0] = True
                                    span_state[idx] = "retrying"
                                    span_note[idx] = "waiting for network"
                            if can_wait:
                                _emit_multi_telemetry(writer, force=True, state_note="Network offline — waiting to reconnect…")
                                _sleep_interruptible(wait_step, stop_event, pause_event, release_on_pause)
                                continue
                        if attempt + 1 < max_attempts:
                            with span_lock:
                                span_state[idx] = "retrying"
                                span_retries[idx] += 1
                                span_note[idx] = str(e)[:64]
                            _emit_multi_telemetry(writer, force=True)
                            if on_retry is not None:
                                try:
                                    on_retry(attempt + 1, e)
                                except Exception:
                                    pass
                            _sleep_interruptible(_retry_delay(attempt, e), stop_event, pause_event, release_on_pause)
                        attempt += 1
                    finally:
                        with span_lock:
                            if idx < len(span_conn_obj) and span_conn_obj[idx] is conn:
                                span_conn_obj[idx] = None
                        _close_conn_now(conn, active_conns, conn_lock)
                        _release_lease(lease)
                        _mark_mirror_done(m_entry, failed=m_failed)
                raise DownloadError(f"span {idx} failed after {retries} retries: {last_err}")

            def _run_speculative_child(parent_idx: int, cand_start: int) -> None:
                conn = None
                lease = None
                m_entry = None
                m_failed = False
                committed_idx: Optional[int] = None
                try:
                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                    if fail_ev.is_set() or degrade_ev.is_set():
                        return
                    m_entry = _pick_mirror()
                    m_url = m_entry["url"]
                    strong_if_range = m_entry["etag"] if _is_strong_etag(m_entry["etag"]) else None
                    if connection_governor is not None:
                        lease = _try_acquire_secondary_lease(connection_governor, m_url, job_id=job_id)
                        if lease is None:
                            # Per-host or global connection cap is currently full; do NOT halt ramp-up permanently.
                            return

                    def _make_hdrs(
                        u: str,
                        *,
                        initial_url: Optional[str] = None,
                        _start: int = cand_start,
                        _ir: Optional[str] = strong_if_range,
                        _src: str = m_url,
                    ) -> dict:
                        h = _headers_for_url(u, base_headers, auth=auth, initial_url=initial_url or _src)
                        h["Range"] = f"bytes={_start}-"
                        if _ir:
                            h["If-Range"] = _ir
                        return h

                    conn, resp, active_url = _request_with_redirects(
                        m_url, _make_hdrs, timeout,
                        redirect_guard=redirect_guard, auth=auth,
                        proxy_mode=proxy_mode, proxy_url=proxy_url,
                        stop_event=stop_event, pause_event=pause_event,
                        release_on_pause=release_on_pause,
                        active_conns=active_conns, conn_lock=conn_lock,
                    )
                    if resp.status in _RAMP_HALT_HTTP_ERRORS or resp.status == 200:
                        m_failed = True
                        # Server throttled/refused extra concurrent connection: drop child silently, keep parent running!
                        if len(mirror_pool) == 1:
                            with span_lock:
                                ramp_state["halted"] = True
                                ramp_reason[0] = (
                                    f"Server rate-limited extra connections (HTTP {resp.status}) — auto-capped"
                                    if resp.status in _RAMP_HALT_HTTP_ERRORS
                                    else "Server ignored secondary Range request — running on active connections"
                                )
                        _emit_multi_telemetry(writer, force=True)
                        return
                    _rs, re_end, _rtotal = _validate_206_response(
                        resp, cand_start, expected_lm=m_entry["last_modified"]
                    )

                    # Commit parent compaction ONLY now that child got HTTP 206 OK!
                    with span_lock:
                        ps, pdone, pe = spans[parent_idx]
                        pcur = ps + pdone
                        if cand_start <= pcur or cand_start > pe:
                            # Parent raced ahead while child was connecting; do not halt future ramp-up.
                            return
                        spans[parent_idx][2] = cand_start - 1
                        committed_idx = len(spans)
                        spans.append([cand_start, 0, pe])
                        span_active.append(True)
                        span_speed.append(0.0)
                        span_started_at.append(time.monotonic())
                        span_last_progress_at.append(time.monotonic())
                        span_bytes_session.append(0)
                        span_state.append("downloading")
                        span_host.append(_split_host(active_url)[1])
                        span_retries.append(0)
                        span_note.append("")
                        span_conn_obj.append(conn)
                        spec_failures[0] = 0
                        ramp_backoff_until[0] = 0.0
                        ramp_state["creating"] = False

                    _emit_multi_telemetry(writer, force=True)
                    # Chain next speculative ramp-up now that this child succeeded!
                    _maybe_spawn_speculative()

                    _stream_span_response(committed_idx, resp, active_url, cand_start, re_end)
                    with span_lock:
                        if committed_idx < len(span_conn_obj) and span_conn_obj[committed_idx] is conn:
                            span_conn_obj[committed_idx] = None
                    _close_conn_now(conn, active_conns, conn_lock)
                    conn = None
                    _release_lease(lease)
                    lease = None
                    _mark_mirror_done(m_entry, failed=False)
                    m_entry = None

                    with span_lock:
                        s, done, e = spans[committed_idx]
                        left = (e - s + 1) - done
                        if left <= 0:
                            span_state[committed_idx] = "done"
                            span_speed[committed_idx] = 0.0
                    if left > 0 and not fail_ev.is_set() and not degrade_ev.is_set() and not canceled() and not paused():
                        _download_span(committed_idx)
                    else:
                        _emit_multi_telemetry(writer, force=True)
                except (_Canceled, DownloadPaused):
                    return
                except _PermanentHttpError as exc:
                    # 404/410/451/403 on resource means the remote resource is gone/forbidden: fail fast!
                    with span_lock:
                        errors.append(exc)
                    fail_ev.set()
                    return
                except Exception as exc:  # noqa
                    if committed_idx is None:
                        # Speculative connection never committed: back off transiently; only halt after repeated failures.
                        with span_lock:
                            any_alive = any(span_active)
                            if any_alive:
                                spec_failures[0] += 1
                                ramp_backoff_until[0] = time.monotonic() + min(1.5 * spec_failures[0], 8.0)
                                if spec_failures[0] >= 4:
                                    ramp_state["halted"] = True
                                return
                            errors.append(exc)
                        fail_ev.set()
                        return
                    if _is_permanent_os_error(exc):
                        with span_lock:
                            errors.append(_PermanentHttpError(str(exc)))
                        fail_ev.set()
                        return
                    if not fail_ev.is_set() and not canceled() and not paused():
                        try:
                            _download_span(committed_idx)
                            return
                        except (_Canceled, DownloadPaused):
                            return
                        except Exception as exc2:  # noqa
                            with span_lock:
                                errors.append(exc2)
                            fail_ev.set()
                finally:
                    with span_lock:
                        if committed_idx is not None and committed_idx < len(span_conn_obj) and span_conn_obj[committed_idx] is conn:
                            span_conn_obj[committed_idx] = None
                    _close_conn_now(conn, active_conns, conn_lock)
                    _release_lease(lease)
                    _mark_mirror_done(m_entry, failed=m_failed)
                    with span_lock:
                        if committed_idx is None:
                            ramp_state["creating"] = False
                        else:
                            span_active[committed_idx] = False
                        ramp_state["active_threads"] -= 1
                    if committed_idx is not None:
                        _maybe_spawn_speculative()

            def _maybe_spawn_speculative() -> None:
                if canceled() or paused() or fail_ev.is_set() or degrade_ev.is_set():
                    return
                spec_target = None
                pending_idx = None
                alloc_now = writer.allocated_bytes if not writer.prealloc_complete else total
                with span_lock:
                    if ramp_state["active_threads"] >= connections:
                        return
                    # First resume any unclaimed incomplete span (e.g. from resumed v2 metadata).
                    for idx, (s, done, e) in enumerate(spans):
                        if not span_active[idx] and done < (e - s + 1):
                            span_active[idx] = True
                            ramp_state["active_threads"] += 1
                            pending_idx = idx
                            break
                    if (
                        pending_idx is None
                        and not ramp_state["creating"]
                        and not ramp_state["halted"]
                        and time.monotonic() >= ramp_backoff_until[0]
                    ):
                        best_idx = _select_steal_target(
                            spans,
                            span_active,
                            span_speed,
                            span_started_at,
                            span_bytes_session,
                            min_split,
                            time.monotonic(),
                        )
                        if best_idx >= 0:
                            s, done, e = spans[best_idx]
                            cur = s + done
                            cand = _choose_split_offset(
                                cur, e,
                                total=total,
                                allocated_bytes=alloc_now,
                                min_split=min_split,
                            )
                            if cand is not None and cur < cand <= e:
                                ramp_state["creating"] = True
                                ramp_state["active_threads"] += 1
                                spec_target = (best_idx, cand)

                if pending_idx is not None:
                    t = threading.Thread(target=_run_existing_span, args=(pending_idx, None), daemon=True)
                    with threads_lock:
                        threads.append(t)
                    t.start()
                    _maybe_spawn_speculative()
                elif spec_target is not None:
                    p_idx, c_start = spec_target
                    t = threading.Thread(target=_run_speculative_child, args=(p_idx, c_start), daemon=True)
                    with threads_lock:
                        threads.append(t)
                    t.start()

            def _run_existing_span(idx: int, preopened=None) -> None:
                try:
                    _download_span(idx, preopened=preopened)
                except (_Canceled, DownloadPaused, _DegradeToSingleStream):
                    return
                except Exception as exc:  # noqa
                    with span_lock:
                        errors.append(exc)
                    fail_ev.set()
                    return
                finally:
                    with span_lock:
                        span_active[idx] = False
                        ramp_state["active_threads"] -= 1
                    _maybe_spawn_speculative()

            # Launch initial active span(s) (1 span on fresh download; up to `connections` on resumed multi-span).
            initial_launches: list[tuple[int, Any]] = []
            with span_lock:
                for idx, (s, done, e) in enumerate(spans):
                    if ramp_state["active_threads"] >= connections:
                        break
                    if not span_active[idx] and done < (e - s + 1):
                        span_active[idx] = True
                        ramp_state["active_threads"] += 1
                        w = warm_stream if (idx == 0 and warm_stream is not None) else None
                        if w is not None:
                            warm_stream = None
                        initial_launches.append((idx, w))

            try:
                for idx, w in initial_launches:
                    t = threading.Thread(target=_run_existing_span, args=(idx, w), daemon=True)
                    with threads_lock:
                        threads.append(t)
                    t.start()
                # Wait until every dynamically spawned thread finishes.
                joined = 0
                while True:
                    with threads_lock:
                        cur_threads = list(threads[joined:])
                    if not cur_threads:
                        break
                    for t in cur_threads:
                        t.join()
                        joined += 1
            finally:
                _drop_warm()
                done_ev.set()
                watcher.join(timeout=1)
                flush_ok = True
                try:
                    writer.flush()
                except Exception as werr:
                    flush_ok = False
                    with span_lock:
                        errors.append(werr)
                if flush_ok and not degrade_ev.is_set():
                    try:
                        _snapshot_meta(writer, force=True)
                    except Exception as merr:
                        with span_lock:
                            errors.append(merr)
                writer.close()

            if degrade_ev.is_set():
                for p in (part_path, meta_path):
                    try:
                        if os.path.exists(p):
                            os.remove(p)
                    except OSError:
                        pass
                raise _DegradeToSingleStream()
            if canceled():
                raise DownloadError("canceled")
            if paused():
                raise DownloadPaused("paused")
            if errors:
                err0 = errors[0]
                raise err0 if isinstance(err0, DownloadError) else DownloadError(f"segment errors: {err0}")

            got = os.path.getsize(part_path)
            if total and got != total:
                raise DownloadError(f"size mismatch: got {got}, expected {total}")
            _verify_span_coverage(spans, total)
            if checksum:
                actual_sum = file_checksum(part_path, checksum_type)
                if actual_sum.lower() != checksum.lower():
                    qpath = quarantine_file(part_path, dest, actual_hash=actual_sum)
                    try:
                        if os.path.exists(meta_path):
                            os.remove(meta_path)
                    except OSError:
                        pass
                    shutil.rmtree(parts_dir, ignore_errors=True)
                    raise ChecksumMismatchError(
                        f"checksum mismatch ({checksum_type}): got {actual_sum}, expected {checksum}; quarantined at {qpath}",
                        quarantine_path=qpath,
                        checksum_type=checksum_type,
                        actual=actual_sum,
                        expected=checksum,
                    )
            replace_with_retry(part_path, dest)
            if os.path.exists(meta_path):
                try:
                    os.remove(meta_path)
                except OSError:
                    pass
            shutil.rmtree(parts_dir, ignore_errors=True)
            _emit_multi_telemetry(None, force=True)

        # ---------- single-stream path ----------
        def _run_single_path() -> bool:
            """Run single-stream transfer. Returns True if it upgraded live to multi-segment."""
            nonlocal warm_stream, total, known_total, decompressed_stream, transfer_url
            old_meta = None
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    old_meta = json.load(f)
            except (OSError, ValueError):
                old_meta = None

            old_url = old_meta.get("url") if isinstance(old_meta, dict) else None
            old_total = int(old_meta.get("total") or 0) if isinstance(old_meta, dict) else 0
            old_etag = old_meta.get("etag") if isinstance(old_meta, dict) else None
            old_lm = old_meta.get("last_modified") if isinstance(old_meta, dict) else None
            url_ok = (old_url in (source_url, transfer_url)) or (allow_url_change and (old_total == total or total == 0 or old_total == 0))
            total_ok = (old_total == 0 or total == 0 or old_total == total)
            etag_ok = _etags_compatible(old_etag, info.etag, old_lm=old_lm, new_lm=info.last_modified, total_ok=total_ok)
            lm_ok = (not info.last_modified or not old_lm or old_lm == info.last_modified)

            if old_meta is not None and not (url_ok and total_ok and etag_ok and lm_ok):
                for p in (part_path, meta_path):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            elif old_meta is None and os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except OSError:
                    pass
            elif old_meta is not None and total == 0 and old_total > 0:
                total = old_total

            cur_etag = info.etag or old_etag
            cur_lm = info.last_modified or old_lm

            def _single_reason_text() -> str:
                if req_method != "GET":
                    return f"HTTP {req_method} request uses a single stream"
                if connections <= 1:
                    return "Configured for 1 connection"
                if decompressed_stream:
                    return "Server sent compressed Content-Encoding (single-stream decompression)"
                if total <= 0:
                    return "Server did not send Content-Length (streaming download)"
                if not info.supports_ranges or degraded_from_multi:
                    return "Server does not support HTTP Range requests"
                return f"Small file ({total} B) — single connection is fastest"

            def _write_single_meta(cur_done: int, active_u: str) -> None:
                eff_mode = "single" if total > 0 else "stream_unknown"
                span_end = (total - 1) if total > 0 else -1
                _atomic_write_json(meta_path, {
                    "version": 2,
                    "mode": eff_mode,
                    "supports_ranges": bool(info.supports_ranges and not degraded_from_multi),
                    "single_reason": _single_reason_text(),
                    "url": source_url,
                    "final_url": active_u,
                    "total": total,
                    "etag": cur_etag,
                    "last_modified": cur_lm,
                    "spans": [[0, max(0, int(cur_done)), span_end]],
                })

            existing = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            if os.path.exists(part_path):
                _write_single_meta(existing, transfer_url)

            if total and existing > total:
                with open(part_path, "r+b") as fb:
                    fb.truncate(total)
                existing = total
            lock = threading.Lock()
            if progress:
                progress(existing, total)

            s_conn_lock = threading.Lock()
            s_active_conns: set = set()
            done_ev = threading.Event()
            last_s_tele = [0.0]
            last_s_meta = [0.0]

            def _emit_single_tele(
                cur_done: int,
                *,
                state: str = "downloading",
                speed_bps: float = 0.0,
                host_str: str = "",
                retries_n: int = 0,
                note: str = "",
                waiting_net: bool = False,
                force: bool = False,
            ) -> None:
                if on_telemetry is None:
                    return
                now_t = time.monotonic()
                if not force and (now_t - last_s_tele[0]) < 0.15:
                    return
                last_s_tele[0] = now_t
                eff_mode = "single" if total > 0 else "stream_unknown"
                span_end = (total - 1) if total > 0 else -1
                is_act = state in ("downloading", "connecting", "retrying")
                _push_telemetry(make_transfer_snapshot(
                    mode=eff_mode,
                    total=total,
                    downloaded=cur_done,
                    allocated_bytes=cur_done,
                    max_connections=connections,
                    active_connections=1 if is_act else 0,
                    supports_ranges=bool(info.supports_ranges and not degraded_from_multi),
                    single_reason=_single_reason_text(),
                    spans=[[0, cur_done, span_end, state, 1]],
                    connections=[{
                        "id": 1,
                        "state": state,
                        "start": 0,
                        "end": span_end,
                        "downloaded": cur_done,
                        "total": total,
                        "speed": round(speed_bps, 1) if state == "downloading" else 0.0,
                        "host": host_str or _split_host(transfer_url)[1],
                        "retries": retries_n,
                        "note": note,
                    }],
                    state_note=("Network offline — waiting to reconnect…" if waiting_net else note or None),
                    waiting_network=waiting_net,
                ))

            def _single_watcher():
                while not done_ev.wait(0.06):
                    if canceled() or paused():
                        with s_conn_lock:
                            conns_snap = list(s_active_conns)
                        for c in conns_snap:
                            _close_conn_now(c, s_active_conns, s_conn_lock)

            watcher = threading.Thread(target=_single_watcher, daemon=True)
            watcher.start()

            eff_stop = stop_event
            if release_on_pause and pause_event is not None:
                class _PauseOrStopS:
                    def is_set(self):
                        return (stop_event is not None and stop_event.is_set()) or pause_event.is_set()
                    def wait(self, t=0):
                        time.sleep(min(0.05, t))
                eff_stop = _PauseOrStopS()

            last_err: Optional[Exception] = None
            ok = False
            upgraded_to_multi = False
            net_wait_used = 0.0
            attempt = 0
            try:
                while attempt < max_attempts:
                    conn = None
                    lease = None
                    handed_off = False
                    try:
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        start = os.path.getsize(part_path) if os.path.exists(part_path) else 0
                        counter = [start]
                        mode = "ab"
                        _emit_single_tele(start, state="connecting", retries_n=attempt, force=True)

                        if attempt == 0 and start == 0 and warm_stream is not None:
                            conn, resp, active_url, lease = warm_stream
                            warm_stream = None
                            with s_conn_lock:
                                s_active_conns.add(conn)
                        else:
                            lease = _acquire_primary_lease(
                                connection_governor, transfer_url, job_id=job_id,
                                stop_event=stop_event, pause_event=pause_event,
                                release_on_pause=release_on_pause,
                            )

                            def _make_hdrs(u: str, *, initial_url: Optional[str] = None, _st: int = start, _et: Optional[str] = cur_etag) -> dict:
                                h = _headers_for_url(u, base_headers, auth=auth, initial_url=initial_url or source_url)
                                if req_method == "GET" and _st > 0:
                                    h["Range"] = f"bytes={_st}-"
                                    if _is_strong_etag(_et):
                                        h["If-Range"] = _et
                                return h

                            conn, resp, active_url = _request_with_redirects(
                                transfer_url, _make_hdrs, timeout,
                                method=req_method, body=req_body,
                                redirect_guard=redirect_guard, auth=auth,
                                proxy_mode=proxy_mode, proxy_url=proxy_url,
                                stop_event=stop_event, pause_event=pause_event,
                                release_on_pause=release_on_pause,
                                active_conns=s_active_conns, conn_lock=s_conn_lock,
                            )
                        if resp.status == 416:
                            r416_total = _parse_416_total(resp.headers.get("Content-Range", ""))
                            resolved_total = r416_total if r416_total is not None else total
                            if resolved_total is not None and start == resolved_total and (start > 0 or resolved_total == 0):
                                total = resolved_total
                                if resolved_total == 0 and not os.path.exists(part_path):
                                    with open(part_path, "wb"):
                                        pass
                                _write_single_meta(start, active_url)
                                ok = True
                                break
                            try:
                                os.remove(part_path)
                            except OSError:
                                pass
                            if attempt + 1 < max_attempts:
                                attempt += 1
                                continue
                            raise DownloadError("HTTP 416: invalid partial range")
                        if resp.status in _PERMANENT_HTTP_ERRORS:
                            raise _PermanentHttpError(f"HTTP {resp.status}")
                        if resp.status in _TRANSIENT_HTTP_ERRORS:
                            ra = _parse_retry_after(resp.headers.get("Retry-After"))
                            raise _RetryableHttpError(f"HTTP {resp.status}", status=resp.status, retry_after=ra)
                        if resp.status not in (200, 206):
                            raise DownloadError(f"HTTP {resp.status}")

                        # P0 Captive Portal / Login HTML protection BEFORE touching .part
                        if _is_unexpected_html_response(
                            resp.headers.get("Content-Type"), dest, source_url,
                            existing_bytes=start, allow_html=allow_html,
                        ):
                            raise _PermanentHttpError(
                                "server returned an unexpected HTML page instead of the requested file "
                                "(possible login page, captive portal, or expired link); existing partial data was preserved"
                            )

                        resp_enc = _resp_content_encoding(resp.headers)
                        decomp = None
                        if resp_enc in ("gzip", "x-gzip"):
                            decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                            decompressed_stream = True
                        elif resp_enc == "deflate":
                            decomp = zlib.decompressobj(zlib.MAX_WBITS)
                            decompressed_stream = True
                        elif resp_enc != "identity":
                            raise DownloadError(f"unsupported Content-Encoding from server: {resp_enc}")

                        cl_hdr = resp.headers.get("Content-Length")
                        expected_resp_len = int(cl_hdr) if (cl_hdr and cl_hdr.isdigit()) else None
                        resp_etag = resp.headers.get("ETag") or cur_etag
                        resp_lm = resp.headers.get("Last-Modified") or cur_lm
                        resp_accepts_ranges = (resp.headers.get("Accept-Ranges") or "").lower() == "bytes"

                        if resp.status == 206:
                            cr = _parse_content_range(resp.headers.get("Content-Range", ""))
                            if not cr:
                                raise DownloadError("206 response without a valid Content-Range")
                            rs, _re_end, rtotal = cr
                            if rs != start:
                                try:
                                    os.remove(part_path)
                                except OSError:
                                    pass
                                raise DownloadError(f"Content-Range starts at {rs}, expected {start}")
                            if total and rtotal is not None and rtotal != total:
                                try:
                                    os.remove(part_path)
                                    os.remove(meta_path)
                                except OSError:
                                    pass
                                raise DownloadError(f"remote size changed: {rtotal} != {total}")
                            if not total and rtotal is not None:
                                total = rtotal
                            info.supports_ranges = True
                        else:
                            if start > 0:
                                mode = "wb"
                                counter[0] = 0
                                start = 0
                            if not total and expected_resp_len is not None and decomp is None:
                                total = expected_resp_len
                            if resp_accepts_ranges and decomp is None:
                                info.supports_ranges = True

                        if decomp is not None:
                            total = 0
                            known_total = None

                        # Live Single -> Multi Upgrade: if probe missed Content-Length/Ranges but GET revealed both!
                        if (
                            not degraded_from_multi
                            and req_method == "GET"
                            and start == 0
                            and decomp is None
                            and connections > 1
                            and info.supports_ranges
                            and total >= max(CHUNK * 2, 1024)
                        ):
                            with s_conn_lock:
                                s_active_conns.discard(conn)
                            info.size = total
                            info.final_url = active_url
                            info.etag = resp_etag
                            info.last_modified = resp_lm
                            known_total = total
                            transfer_url = active_url
                            warm_stream = (conn, resp, active_url, lease)
                            handed_off = True
                            upgraded_to_multi = True
                            break

                        if max_bytes is not None and max_bytes > 0 and total and total > max_bytes:
                            raise _PermanentHttpError(
                                f"download size {total} exceeds policy limit {max_bytes} bytes"
                            )
                        cur_etag = resp_etag
                        cur_lm = resp_lm
                        _write_single_meta(counter[0], active_url)
                        last_s_meta[0] = time.monotonic()

                        remaining = (total - start) if (total and decomp is None) else None
                        resp_read = 0
                        s_t0 = time.monotonic()
                        s_bytes_win = 0
                        s_host = _split_host(active_url)[1]
                        next_disk_chk = 32 * 1024 * 1024
                        _emit_single_tele(counter[0], state="downloading", host_str=s_host, retries_n=attempt, force=True)

                        with open(part_path, mode) as sink:
                            while remaining is None or remaining > 0:
                                _abort_if_needed(stop_event, pause_event, release_on_pause)
                                eff_chunk = _effective_chunk(limiter, CHUNK)
                                n = eff_chunk if remaining is None else min(eff_chunk, remaining)
                                block = resp.read(n)
                                if not block:
                                    break
                                resp_read += len(block)
                                out_block = decomp.decompress(block) if decomp is not None else block
                                if out_block:
                                    next_total = counter[0] + len(out_block)
                                    if max_bytes is not None and max_bytes > 0 and next_total > max_bytes:
                                        raise _PermanentHttpError(
                                            f"download exceeded policy limit of {max_bytes} bytes"
                                        )
                                    if byte_budget_check is not None:
                                        byte_budget_check(next_total, len(out_block))
                                    sink.write(out_block)
                                    sink.flush()
                                    if remaining is not None:
                                        remaining -= len(out_block)
                                    with lock:
                                        counter[0] += len(out_block)
                                        s_bytes_win += len(out_block)
                                        if progress:
                                            progress(counter[0], total)
                                    # Periodic disk-space guard during unknown-size streaming
                                    if total == 0 and counter[0] >= next_disk_chk:
                                        next_disk_chk = counter[0] + 32 * 1024 * 1024
                                        ok_sp, sp_err = check_disk_space_and_writable(
                                            os.path.dirname(dest) or ".",
                                            required_bytes=16 * 1024 * 1024,
                                        )
                                        if not ok_sp:
                                            raise _PermanentHttpError(sp_err or "insufficient disk space")
                                if limiter.acquire(len(block), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                                    raise _Canceled()
                                if domain_limiter is not None:
                                    if domain_limiter.acquire(active_url, len(block), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                                        raise _Canceled()
                                now_m = time.monotonic()
                                if (now_m - last_s_meta[0]) >= 0.5:
                                    _write_single_meta(counter[0], active_url)
                                    last_s_meta[0] = now_m
                                dt_s = max(0.05, now_m - s_t0)
                                _emit_single_tele(
                                    counter[0], state="downloading",
                                    speed_bps=float(s_bytes_win) / dt_s,
                                    host_str=s_host, retries_n=attempt,
                                )
                            if decomp is not None:
                                tail = decomp.flush()
                                if tail:
                                    sink.write(tail)
                                    sink.flush()
                                    with lock:
                                        counter[0] += len(tail)
                                        if progress:
                                            progress(counter[0], total)

                        # Detect premature EOF on Content-Length responses even if probe() failed.
                        unread = getattr(resp, "length", None)
                        if unread not in (None, 0):
                            raise DownloadError(f"truncated response: {unread} bytes remaining")
                        if expected_resp_len is not None and resp_read < expected_resp_len:
                            raise DownloadError(f"short response: read {resp_read}, expected {expected_resp_len}")
                        if total and decomp is None and os.path.getsize(part_path) < total:
                            raise DownloadError(f"short body: got {os.path.getsize(part_path)}, expected {total}")
                        _write_single_meta(counter[0], active_url)
                        _emit_single_tele(counter[0], state="done", host_str=s_host, retries_n=attempt, force=True)
                        ok = True
                        break
                    except (_Canceled, DownloadPaused):
                        raise
                    except _PermanentHttpError as e:
                        last_err = e
                        break
                    except Exception as e:  # noqa
                        if _is_permanent_os_error(e):
                            last_err = _PermanentHttpError(str(e))
                            break
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        last_err = e
                        if retries > 0 and _is_network_offline_error(e) and network_wait_seconds > 0.0 and net_wait_used < network_wait_seconds:
                            wait_step = 4.0
                            net_wait_used += wait_step
                            _emit_single_tele(
                                counter[0], state="retrying", retries_n=attempt,
                                note="waiting for network", waiting_net=True, force=True,
                            )
                            _sleep_interruptible(wait_step, stop_event, pause_event, release_on_pause)
                            continue
                        if attempt + 1 < max_attempts:
                            _emit_single_tele(
                                counter[0], state="retrying", retries_n=attempt + 1,
                                note=str(e)[:64], force=True,
                            )
                            if on_retry is not None:
                                try:
                                    on_retry(attempt + 1, e)
                                except Exception:
                                    pass
                            _sleep_interruptible(_retry_delay(attempt, e), stop_event, pause_event, release_on_pause)
                        attempt += 1
                    finally:
                        if not handed_off:
                            _close_conn_now(conn, s_active_conns, s_conn_lock)
                            _release_lease(lease)
            finally:
                if not upgraded_to_multi:
                    _drop_warm()
                done_ev.set()
                watcher.join(timeout=1)
                if not ok and not upgraded_to_multi and not os.path.exists(part_path) and os.path.exists(meta_path):
                    try:
                        os.remove(meta_path)
                    except OSError:
                        pass

            if upgraded_to_multi:
                return True
            if canceled():
                raise DownloadError("canceled")
            if paused():
                raise DownloadPaused("paused")
            if not ok:
                raise last_err if isinstance(last_err, _PermanentHttpError) else DownloadError(
                    f"download failed after {retries} retries: {last_err}"
                )
            got_size = os.path.getsize(part_path)
            if total and not decompressed_stream and got_size != total:
                raise DownloadError(f"size mismatch: got {got_size}, expected {total}")
            if checksum:
                got_hash = file_checksum(part_path, checksum_type)
                if got_hash.lower() != checksum.lower():
                    qpath = quarantine_file(part_path, dest, actual_hash=got_hash)
                    try:
                        if os.path.exists(meta_path):
                            os.remove(meta_path)
                    except OSError:
                        pass
                    raise ChecksumMismatchError(
                        f"checksum mismatch ({checksum_type}): got {got_hash}, expected {checksum}; quarantined at {qpath}",
                        quarantine_path=qpath,
                        checksum_type=checksum_type,
                        actual=got_hash,
                        expected=checksum,
                    )
            replace_with_retry(part_path, dest)
            if os.path.exists(meta_path):
                try:
                    os.remove(meta_path)
                except OSError:
                    pass
            return False

        use_multi = (
            req_method == "GET"
            and total >= max(CHUNK * 2, 1024)
            and info.supports_ranges
            and connections > 1
        )
        if use_multi:
            try:
                _run_multi_path()
            except _DegradeToSingleStream:
                degraded_from_multi = True
                info.supports_ranges = False
                _run_single_path()
        else:
            upgraded = _run_single_path()
            if upgraded:
                try:
                    _run_multi_path()
                except _DegradeToSingleStream:
                    degraded_from_multi = True
                    info.supports_ranges = False
                    _run_single_path()

        # ---------- integrity ----------
        if known_total is not None and not decompressed_stream:
            actual = os.path.getsize(dest)
            if actual != known_total:
                try:
                    os.remove(dest)
                except OSError:
                    pass
                raise DownloadError(f"final size mismatch: {actual} != {known_total}")
        return dest
