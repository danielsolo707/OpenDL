"""Pure-Python multi-segment HTTP(S) downloader with FDM-style spans, resume, proxy, speed limit, retries, checksum."""
from __future__ import annotations

import http.client
import json
import os
import random
import re
import shutil
import socket
import threading
import time
from typing import Optional
from urllib.parse import urljoin

from ..core.errors import DownloadError, DownloadPaused, file_checksum, validate_checksum_type
from ..core.net import (
    DEFAULT_USER_AGENT,
    ProxiedHTTPConnection,
    ProxiedHTTPSConnection,
    is_loopback_host,
    resolve_proxy_for,
    ssl_context_for,
)
from ..core.probe import ProbeInfo, _origin_of, _strip_sensitive_headers, probe
from ..core.ratelimit import RateLimiter

CHUNK = 65536
_REDIRECT_CODES = (301, 302, 303, 307, 308)
_PERMANENT_HTTP_ERRORS = {400, 404, 410, 451}
_TRANSIENT_NET_ERRORS = {
    "SSLEOFError", "SSLError", "ConnectionResetError", "ConnectionAbortedError",
    "TimeoutError", "RemoteDisconnected", "IncompleteRead", "ProtocolError",
}


def _retry_delay(attempt: int, err: Exception) -> float:
    """Backoff with a longer pause for transient TLS/connection drops."""
    if type(err).__name__ in _TRANSIENT_NET_ERRORS:
        return min(2.0 * (2 ** attempt), 15.0) + random.random()
    return min(0.5 * (attempt + 1), 3.0)


class _Canceled(Exception):
    pass


class _PermanentHttpError(DownloadError):
    pass


def _split_host(url: str):
    from urllib.parse import urlparse
    p = urlparse(url)
    scheme = p.scheme or "http"
    host = p.hostname or ""
    port = p.port or (443 if scheme == "https" else 80)
    path = p.path or "/"
    if p.query:
        path += "?" + p.query
    return scheme, host, port, path


def _is_strong_etag(etag: Optional[str]) -> bool:
    return bool(etag) and not etag.lstrip().startswith("W/")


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
        os.replace(tmp, path)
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


def _request_with_redirects(
    url: str,
    req_headers_fn,
    timeout: int,
    *,
    redirect_guard=None,
    auth=None,
    proxy_mode: str = "system",
    proxy_url: Optional[str] = None,
    max_hops: int = 8,
    stop_event=None,
    pause_event=None,
    release_on_pause: bool = False,
    active_conns=None,
    conn_lock=None,
):
    """Open an HTTP(S) GET response, following safe redirects."""
    initial_url = url
    cur_url = url
    for _ in range(max_hops + 1):
        _abort_if_needed(stop_event, pause_event, release_on_pause)
        scheme, host, port, path = _split_host(cur_url)
        try:
            hdrs = req_headers_fn(cur_url, initial_url=initial_url)
        except TypeError:
            hdrs = req_headers_fn(cur_url)
        conn = _open_conn(
            scheme, host, port, timeout, auth=auth, url=cur_url,
            proxy_mode=proxy_mode, proxy_url=proxy_url,
        )
        if active_conns is not None and conn_lock is not None:
            with conn_lock:
                active_conns.add(conn)
        try:
            conn.request("GET", path, headers=hdrs)
            resp = conn.getresponse()
            if resp.status in _REDIRECT_CODES:
                loc = resp.getheader("Location")
                _close_conn_now(conn, active_conns, conn_lock)
                if not loc:
                    raise DownloadError(f"HTTP {resp.status} redirect without Location")
                nxt = urljoin(cur_url, loc)
                if redirect_guard is not None and not redirect_guard(nxt):
                    raise DownloadError(f"blocked redirect: {nxt}")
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


def _write_all_at(fp, offset: int, data: bytes) -> None:
    fp.seek(offset)
    mv = memoryview(data)
    sent = 0
    while sent < len(mv):
        n = fp.write(mv[sent:])
        if not n:
            raise OSError("short write to .part file")
        sent += n


def _http_get_range(
    url, start, end, base_headers, timeout, sink, limiter, progress,
    total, counter, lock, stop_event, pause_event, retries, chunk=CHUNK,
    domain_limiter=None, expected_total=None, if_range=None,
    redirect_guard=None, auth=None, proxy_mode="system", proxy_url=None,
):
    """Compatibility helper: download bytes [start, end] sequentially into `sink`."""
    initial_pos = sink.tell()
    written = 0
    last_err = None
    strong_if_range = if_range if _is_strong_etag(if_range) else None
    max_attempts = 1 + max(0, int(retries))
    attempt = 0

    while attempt < max_attempts:
        _abort_if_needed(stop_event, pause_event, False)
        cur_start = start + written
        if cur_start > end:
            return
        conn = None
        try:
            def _make_hdrs(u: str, *, initial_url: Optional[str] = None) -> dict:
                h = _headers_for_url(u, base_headers, auth=auth, initial_url=initial_url or url)
                h["Range"] = f"bytes={cur_start}-{end}"
                if strong_if_range:
                    h["If-Range"] = strong_if_range
                return h

            conn, resp, active_url = _request_with_redirects(
                url, _make_hdrs, timeout, redirect_guard=redirect_guard, auth=auth,
                proxy_mode=proxy_mode, proxy_url=proxy_url,
                stop_event=stop_event, pause_event=pause_event,
            )
            if resp.status == 200:
                raise DownloadError("server ignored Range request (HTTP 200)")
            if resp.status in _PERMANENT_HTTP_ERRORS:
                raise _PermanentHttpError(f"HTTP {resp.status} for range {cur_start}-{end}")
            if resp.status != 206:
                raise DownloadError(f"HTTP {resp.status} for range {cur_start}-{end}")
            cr = _parse_content_range(resp.headers.get("Content-Range", ""))
            if not cr:
                raise DownloadError("206 response without a valid Content-Range")
            rs, re_end, rtotal = cr
            if rs != cur_start:
                raise DownloadError(f"Content-Range starts at {rs}, expected {cur_start}")
            if re_end < cur_start:
                raise DownloadError(f"invalid Content-Range end {re_end} < start {cur_start}")
            if expected_total and rtotal is not None and rtotal != expected_total:
                raise DownloadError(f"remote size changed: {rtotal} != {expected_total}")

            resp_target = min(end, re_end)
            remaining = resp_target - cur_start + 1
            resp_read = 0
            while remaining > 0:
                _abort_if_needed(stop_event, pause_event, False)
                read_sz = min(_effective_chunk(limiter, chunk), remaining)
                block = resp.read(read_sz)
                if not block:
                    break
                sink.write(block)
                sink.flush()
                written += len(block)
                resp_read += len(block)
                remaining -= len(block)
                if limiter.acquire(len(block), stop_event=stop_event, pause_event=pause_event) is False:
                    raise _Canceled()
                if domain_limiter is not None:
                    domain_limiter.acquire(active_url, len(block), stop_event=stop_event, pause_event=pause_event)
                with lock:
                    counter[0] += len(block)
                    if progress:
                        progress(counter[0], total)
            if start + written > end:
                return
            unread = getattr(resp, "length", None)
            if remaining == 0 and resp_target < end and unread in (None, 0):
                # Server capped this 206 response below `end`; continue without counting as an error.
                continue
            raise DownloadError(f"short range body: {end - (start + written) + 1} bytes missing for {cur_start}-{end}")
        except (_Canceled, DownloadPaused):
            raise
        except _PermanentHttpError:
            raise
        except Exception as e:  # noqa
            last_err = e
            if sink.tell() < initial_pos:
                try:
                    sink.seek(initial_pos)
                    sink.truncate()
                except OSError:
                    pass
            if attempt + 1 < max_attempts:
                _sleep_interruptible(_retry_delay(attempt, e), stop_event, pause_event, False)
            attempt += 1
        finally:
            _close_conn_now(conn)
    raise DownloadError(f"range {start}-{end} failed after {retries} retries: {last_err}")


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
    ) -> str:
        dest = os.path.abspath(dest)
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        base_headers = dict(headers or {})
        source_url = url

        if probe_info is not None:
            info = probe_info
        else:
            info = probe(
                source_url, headers=base_headers, timeout=timeout,
                redirect_guard=redirect_guard, auth=auth,
                proxy_mode=proxy_mode, proxy_url=proxy_url,
                retries=min(2, max(0, int(retries))),
            )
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
        transfer_url = info.final_url or source_url
        total = info.size if info.size >= 0 else 0
        connections = max(1, int(connections))
        limiter = limiter or RateLimiter(speed_limit)
        max_attempts = 1 + max(0, int(retries))

        parts_dir = dest + ".opendl-parts"
        meta_path = dest + ".opendl"
        part_path = dest + ".part"

        def canceled() -> bool:
            return stop_event is not None and stop_event.is_set()

        def paused() -> bool:
            return release_on_pause and pause_event is not None and pause_event.is_set()

        # ---------- multi-segment FDM-style pre-allocated .part + span metadata ----------
        use_multi = total >= max(CHUNK * 2, 1024) and info.supports_ranges and connections > 1
        if use_multi:
            old = None
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    old = json.load(f)
            except (OSError, ValueError):
                old = None

            old_url = old.get("url") if isinstance(old, dict) else None
            old_total = int(old.get("total") or 0) if isinstance(old, dict) else 0
            old_etag = old.get("etag") if isinstance(old, dict) else None
            url_ok = old_url in (source_url, transfer_url)
            total_ok = (old_total == 0 or old_total == total)
            etag_ok = (not info.etag or not old_etag or old_etag == info.etag)
            compatible = (old is not None and url_ok and total_ok and etag_ok)

            spans: Optional[list[list[int]]] = None
            if compatible and os.path.isfile(part_path):
                part_size = os.path.getsize(part_path)
                if old.get("version") == 2:
                    v2 = _validate_v2_spans(old.get("spans"), total, part_size)
                    if v2 is not None:
                        spans = _compact_completed_and_rebalance(v2, total, connections)
                elif 0 < part_size <= total:
                    # Upgrade compatible v1 single-stream .part (even when old_total was 0).
                    done_span = [[0, part_size, part_size - 1]]
                    if part_size < total:
                        spans = done_span + _split_interval(part_size, total - 1, connections)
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
                spans = _split_interval(0, total - 1, connections)
            elif os.path.isdir(parts_dir):
                shutil.rmtree(parts_dir, ignore_errors=True)

            span_lock = threading.Lock()
            io_lock = threading.Lock()
            meta_save_lock = threading.Lock()
            conn_lock = threading.Lock()
            active_conns: set = set()
            span_active = [False] * len(spans)
            last_meta_flush = [time.monotonic()]

            def _snapshot_meta(flush_fp=None, force: bool = False):
                now = time.monotonic()
                if not force and now - last_meta_flush[0] < 0.5:
                    return
                with meta_save_lock:
                    if not force and time.monotonic() - last_meta_flush[0] < 0.5:
                        return
                    if flush_fp is not None:
                        with io_lock:
                            try:
                                flush_fp.flush()
                            except OSError:
                                pass
                    with span_lock:
                        snap = {
                            "version": 2,
                            "url": source_url,
                            "final_url": transfer_url,
                            "total": total,
                            "etag": info.etag,
                            "spans": [list(sp) for sp in spans],
                        }
                    _atomic_write_json(meta_path, snap)
                    last_meta_flush[0] = time.monotonic()

            done_initial = sum(sp[1] for sp in spans)
            counter = [done_initial]
            if progress:
                progress(counter[0], total)

            part_mode = "r+b" if os.path.exists(part_path) else "w+b"
            part_fp = open(part_path, part_mode, buffering=0)
            _snapshot_meta(part_fp, force=True)

            done_ev = threading.Event()
            fail_ev = threading.Event()
            errors: list[Exception] = []

            def _abort_watcher():
                while not done_ev.wait(0.06):
                    if canceled() or paused() or fail_ev.is_set():
                        with conn_lock:
                            conns_snap = list(active_conns)
                        for c in conns_snap:
                            _close_conn_now(c, active_conns, conn_lock)
                        break

            watcher = threading.Thread(target=_abort_watcher, daemon=True)
            watcher.start()

            def _claim_next_span() -> Optional[int]:
                if fail_ev.is_set():
                    return None
                with span_lock:
                    for idx, (s, done, e) in enumerate(spans):
                        if not span_active[idx] and done < (e - s + 1):
                            span_active[idx] = True
                            return idx
                    # Dynamic work-stealing: split largest active span if enough remains.
                    best_idx = -1
                    best_rem = 0
                    min_steal = max(CHUNK * 4, 262144)
                    for idx, (s, done, e) in enumerate(spans):
                        if not span_active[idx]:
                            continue
                        rem = (e - (s + done) + 1)
                        if rem >= min_steal and rem > best_rem:
                            best_rem = rem
                            best_idx = idx
                    if best_idx >= 0:
                        s, done, e = spans[best_idx]
                        cur = s + done
                        mid = max(cur + CHUNK * 2, cur + best_rem // 2)
                        if mid <= e:
                            spans[best_idx][2] = mid - 1
                            new_idx = len(spans)
                            spans.append([mid, 0, e])
                            span_active.append(True)
                            return new_idx
                return None

            def _download_span(idx: int) -> None:
                strong_if_range = info.etag if _is_strong_etag(info.etag) else None
                eff_stop = stop_event
                if release_on_pause and pause_event is not None:
                    # RateLimiter should break immediately on pause rather than sleeping forever.
                    class _PauseOrStop:
                        def is_set(self):
                            return (stop_event is not None and stop_event.is_set()) or pause_event.is_set() or fail_ev.is_set()
                        def wait(self, t=0):
                            time.sleep(min(0.05, t))
                    eff_stop = _PauseOrStop()

                last_err = None
                attempt = 0
                while attempt < max_attempts:
                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                    if fail_ev.is_set():
                        return
                    with span_lock:
                        s, done, e = spans[idx]
                        cur_start = s + done
                        cur_end = e
                    if cur_start > cur_end:
                        return
                    conn = None
                    try:
                        def _make_hdrs(u: str, *, initial_url: Optional[str] = None) -> dict:
                            h = _headers_for_url(u, base_headers, auth=auth, initial_url=initial_url or source_url)
                            h["Range"] = f"bytes={cur_start}-{cur_end}"
                            if strong_if_range:
                                h["If-Range"] = strong_if_range
                            return h

                        conn, resp, active_url = _request_with_redirects(
                            transfer_url, _make_hdrs, timeout,
                            redirect_guard=redirect_guard, auth=auth,
                            proxy_mode=proxy_mode, proxy_url=proxy_url,
                            stop_event=stop_event, pause_event=pause_event,
                            release_on_pause=release_on_pause,
                            active_conns=active_conns, conn_lock=conn_lock,
                        )
                        if resp.status == 200:
                            raise DownloadError("server ignored Range request (HTTP 200)")
                        if resp.status in _PERMANENT_HTTP_ERRORS:
                            raise _PermanentHttpError(f"HTTP {resp.status} for range {cur_start}-{cur_end}")
                        if resp.status != 206:
                            raise DownloadError(f"HTTP {resp.status} for range {cur_start}-{cur_end}")
                        cr = _parse_content_range(resp.headers.get("Content-Range", ""))
                        if not cr:
                            raise DownloadError("206 response without a valid Content-Range")
                        rs, re_end, rtotal = cr
                        if rs != cur_start:
                            raise DownloadError(f"Content-Range starts at {rs}, expected {cur_start}")
                        if re_end < cur_start:
                            raise DownloadError(f"invalid Content-Range end {re_end} < start {cur_start}")
                        if total and rtotal is not None and rtotal != total:
                            raise DownloadError(f"remote size changed: {rtotal} != {total}")

                        resp_read = 0
                        while True:
                            _abort_if_needed(stop_event, pause_event, release_on_pause)
                            if fail_ev.is_set():
                                return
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
                                take = block[:rem_now] if len(block) > rem_now else block
                            if not take:
                                break
                            with io_lock:
                                _write_all_at(part_fp, cur, take)
                            with span_lock:
                                spans[idx][1] += len(take)
                                counter[0] += len(take)
                                cur_total_done = counter[0]
                            resp_read += len(take)
                            _snapshot_meta(part_fp, force=False)
                            if limiter.acquire(len(take), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                                _abort_if_needed(stop_event, pause_event, release_on_pause)
                                if fail_ev.is_set():
                                    return
                                raise _Canceled()
                            if domain_limiter is not None:
                                if domain_limiter.acquire(active_url, len(take), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                                    if fail_ev.is_set():
                                        return
                                    raise _Canceled()
                            if progress:
                                progress(cur_total_done, total)

                        with span_lock:
                            s, done, e = spans[idx]
                            cur_after = s + done
                            left = (e - s + 1) - done
                        if left <= 0:
                            return
                        unread = getattr(resp, "length", None)
                        if resp_read > 0 and cur_after == re_end + 1 and re_end < e and unread in (None, 0):
                            # Server capped 206 response below span end `e`; request next slice cleanly.
                            continue
                        raise DownloadError(f"short range body: {left} bytes missing for {cur_start}-{e}")
                    except (_Canceled, DownloadPaused):
                        raise
                    except _PermanentHttpError:
                        raise
                    except Exception as e:  # noqa
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        if fail_ev.is_set():
                            return
                        last_err = e
                        if attempt + 1 < max_attempts:
                            _sleep_interruptible(_retry_delay(attempt, e), stop_event, pause_event, release_on_pause)
                        attempt += 1
                    finally:
                        _close_conn_now(conn, active_conns, conn_lock)
                raise DownloadError(f"span {idx} failed after {retries} retries: {last_err}")

            def worker():
                while True:
                    if canceled() or paused() or fail_ev.is_set():
                        return
                    idx = _claim_next_span()
                    if idx is None:
                        return
                    try:
                        _download_span(idx)
                    except (_Canceled, DownloadPaused):
                        return
                    except Exception as exc:  # noqa
                        with span_lock:
                            errors.append(exc)
                        fail_ev.set()
                        return
                    finally:
                        with span_lock:
                            span_active[idx] = False

            n_workers = min(connections, len(spans))
            threads = [threading.Thread(target=worker, daemon=True) for _ in range(n_workers)]
            try:
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            finally:
                done_ev.set()
                watcher.join(timeout=1)
                _snapshot_meta(part_fp, force=True)
                with io_lock:
                    try:
                        part_fp.flush()
                        part_fp.close()
                    except OSError:
                        pass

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
            if checksum:
                actual_sum = file_checksum(part_path, checksum_type)
                if actual_sum.lower() != checksum.lower():
                    try:
                        os.remove(part_path)
                    except OSError:
                        pass
                    try:
                        os.remove(meta_path)
                    except OSError:
                        pass
                    raise DownloadError(
                        f"checksum mismatch ({checksum_type}): got {actual_sum}, expected {checksum}"
                    )
            os.replace(part_path, dest)
            if os.path.exists(meta_path):
                try:
                    os.remove(meta_path)
                except OSError:
                    pass
            shutil.rmtree(parts_dir, ignore_errors=True)

        # ---------- single-stream path ----------
        else:
            old_meta = None
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    old_meta = json.load(f)
            except (OSError, ValueError):
                old_meta = None

            old_url = old_meta.get("url") if isinstance(old_meta, dict) else None
            old_total = int(old_meta.get("total") or 0) if isinstance(old_meta, dict) else 0
            old_etag = old_meta.get("etag") if isinstance(old_meta, dict) else None
            url_ok = old_url in (source_url, transfer_url)
            total_ok = (old_total == 0 or total == 0 or old_total == total)
            etag_ok = (not info.etag or not old_etag or old_etag == info.etag)

            if old_meta is not None and not (url_ok and total_ok and etag_ok):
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
            if os.path.exists(part_path):
                _atomic_write_json(meta_path, {
                    "version": 2,
                    "url": source_url,
                    "final_url": transfer_url,
                    "total": total,
                    "etag": cur_etag,
                })

            existing = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            if total and existing > total:
                with open(part_path, "r+b") as f:
                    f.truncate(total)
                existing = total
            lock = threading.Lock()
            if progress:
                progress(existing, total)

            conn_lock = threading.Lock()
            active_conns: set = set()
            done_ev = threading.Event()

            def _single_watcher():
                while not done_ev.wait(0.06):
                    if canceled() or paused():
                        with conn_lock:
                            conns_snap = list(active_conns)
                        for c in conns_snap:
                            _close_conn_now(c, active_conns, conn_lock)
                        break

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

            last_err = None
            ok = False
            try:
                for attempt in range(max_attempts):
                    conn = None
                    try:
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        start = os.path.getsize(part_path) if os.path.exists(part_path) else 0
                        counter = [start]
                        mode = "ab"

                        def _make_hdrs(u: str, *, initial_url: Optional[str] = None) -> dict:
                            h = _headers_for_url(u, base_headers, auth=auth, initial_url=initial_url or source_url)
                            if start > 0:
                                h["Range"] = f"bytes={start}-"
                                if _is_strong_etag(cur_etag):
                                    h["If-Range"] = cur_etag
                            return h

                        conn, resp, active_url = _request_with_redirects(
                            transfer_url, _make_hdrs, timeout,
                            redirect_guard=redirect_guard, auth=auth,
                            proxy_mode=proxy_mode, proxy_url=proxy_url,
                            stop_event=stop_event, pause_event=pause_event,
                            release_on_pause=release_on_pause,
                            active_conns=active_conns, conn_lock=conn_lock,
                        )
                        if resp.status == 416:
                            r416_total = _parse_416_total(resp.headers.get("Content-Range", ""))
                            resolved_total = r416_total if r416_total is not None else total
                            if resolved_total and start == resolved_total and start > 0:
                                total = resolved_total
                                _atomic_write_json(meta_path, {
                                    "version": 2, "url": source_url, "final_url": active_url,
                                    "total": total, "etag": cur_etag,
                                })
                                ok = True
                                break
                            try:
                                os.remove(part_path)
                            except OSError:
                                pass
                            if attempt + 1 < max_attempts:
                                continue
                            raise DownloadError("HTTP 416: invalid partial range")
                        if resp.status in _PERMANENT_HTTP_ERRORS:
                            raise _PermanentHttpError(f"HTTP {resp.status}")
                        if resp.status not in (200, 206):
                            raise DownloadError(f"HTTP {resp.status}")

                        cl_hdr = resp.headers.get("Content-Length")
                        expected_resp_len = int(cl_hdr) if (cl_hdr and cl_hdr.isdigit()) else None
                        resp_etag = resp.headers.get("ETag") or cur_etag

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
                        else:
                            if start > 0:
                                mode = "wb"
                                counter[0] = 0
                                start = 0
                            if not total and expected_resp_len is not None:
                                total = expected_resp_len

                        if total or resp_etag != cur_etag:
                            cur_etag = resp_etag
                            _atomic_write_json(meta_path, {
                                "version": 2, "url": source_url, "final_url": active_url,
                                "total": total, "etag": cur_etag,
                            })

                        remaining = (total - start) if total else None
                        resp_read = 0
                        with open(part_path, mode) as sink:
                            while remaining is None or remaining > 0:
                                _abort_if_needed(stop_event, pause_event, release_on_pause)
                                eff_chunk = _effective_chunk(limiter, CHUNK)
                                n = eff_chunk if remaining is None else min(eff_chunk, remaining)
                                block = resp.read(n)
                                if not block:
                                    break
                                sink.write(block)
                                sink.flush()
                                resp_read += len(block)
                                if limiter.acquire(len(block), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                                    raise _Canceled()
                                if domain_limiter is not None:
                                    if domain_limiter.acquire(active_url, len(block), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                                        raise _Canceled()
                                if remaining is not None:
                                    remaining -= len(block)
                                with lock:
                                    counter[0] += len(block)
                                    if progress:
                                        progress(counter[0], total)

                        # Detect premature EOF on Content-Length responses even if probe() failed.
                        unread = getattr(resp, "length", None)
                        if unread not in (None, 0):
                            raise DownloadError(f"truncated response: {unread} bytes remaining")
                        if expected_resp_len is not None and resp_read < expected_resp_len:
                            raise DownloadError(f"short response: read {resp_read}, expected {expected_resp_len}")
                        if total and os.path.getsize(part_path) < total:
                            raise DownloadError(f"short body: got {os.path.getsize(part_path)}, expected {total}")
                        ok = True
                        break
                    except (_Canceled, DownloadPaused):
                        raise
                    except _PermanentHttpError as e:
                        last_err = e
                        break
                    except Exception as e:  # noqa
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        last_err = e
                        if attempt + 1 < max_attempts:
                            _sleep_interruptible(_retry_delay(attempt, e), stop_event, pause_event, release_on_pause)
                    finally:
                        _close_conn_now(conn, active_conns, conn_lock)
            finally:
                done_ev.set()
                watcher.join(timeout=1)
                if not ok and not os.path.exists(part_path) and os.path.exists(meta_path):
                    try:
                        os.remove(meta_path)
                    except OSError:
                        pass

            if canceled():
                raise DownloadError("canceled")
            if paused():
                raise DownloadPaused("paused")
            if not ok:
                raise last_err if isinstance(last_err, _PermanentHttpError) else DownloadError(
                    f"download failed after {retries} retries: {last_err}"
                )
            got_size = os.path.getsize(part_path)
            if total and got_size != total:
                raise DownloadError(f"size mismatch: got {got_size}, expected {total}")
            if checksum:
                got = file_checksum(part_path, checksum_type)
                if got.lower() != checksum.lower():
                    try:
                        os.remove(part_path)
                        os.remove(meta_path)
                    except OSError:
                        pass
                    raise DownloadError(f"checksum mismatch ({checksum_type}): got {got}, expected {checksum}")
            os.replace(part_path, dest)
            if os.path.exists(meta_path):
                try:
                    os.remove(meta_path)
                except OSError:
                    pass

        # ---------- integrity ----------
        if total:
            actual = os.path.getsize(dest)
            if actual != total:
                try:
                    os.remove(dest)
                except OSError:
                    pass
                raise DownloadError(f"final size mismatch: {actual} != {total}")
        if checksum:
            got = file_checksum(dest, checksum_type)
            if got.lower() != checksum.lower():
                try:
                    os.remove(dest)
                except OSError:
                    pass
                raise DownloadError(f"checksum mismatch ({checksum_type}): got {got}, expected {checksum}")
        return dest
