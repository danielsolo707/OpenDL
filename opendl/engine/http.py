"""Pure-Python multi-segment HTTP(S) downloader with resume, speed limit, retries, checksum."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import tempfile
import threading
import time
from typing import Optional
from urllib.parse import urljoin, urlparse

from ..core.net import is_loopback_host, ssl_context_for
from ..core.probe import probe
from ..core.ratelimit import RateLimiter

CHUNK = 65536
_REDIRECT_CODES = (301, 302, 303, 307, 308)


class DownloadError(Exception):
    pass


class _Canceled(Exception):
    pass


def _hasher(kind: str):
    kind = (kind or "sha256").lower().replace("-", "").replace("_", "")
    if kind in ("md5",):
        return hashlib.md5()
    if kind in ("sha1", "sha"):
        return hashlib.sha1()
    if kind in ("sha512",):
        return hashlib.sha512()
    if kind in ("sha256",):
        return hashlib.sha256()
    raise ValueError(f"unsupported checksum type: {kind!r}")


def file_checksum(path: str, kind: str = "sha256") -> str:
    h = _hasher(kind)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def validate_checksum_type(kind: str) -> str:
    """Raise ValueError for an unsupported hash name; return it unchanged."""
    _hasher(kind)
    return kind


def _split_host(url: str):
    p = urlparse(url)
    scheme = p.scheme or "http"
    host = p.hostname or ""
    port = p.port or (443 if scheme == "https" else 80)
    path = p.path or "/"
    if p.query:
        path += "?" + p.query
    return scheme, host, port, path


def _open_conn(scheme: str, host: str, port: int, timeout: int, auth=None, url: str = ""):
    ssl_ctx = ssl_context_for(auth, url) if auth is not None else None
    proxy_url = None
    if auth is not None and hasattr(auth, "proxy_for") and not is_loopback_host(host):
        proxy_url = auth.proxy_for(url)
    if proxy_url:
        pp = urlparse(proxy_url)
        phost = pp.hostname or ""
        pport = pp.port or (443 if pp.scheme == "https" else 8080)
        if pport and phost:
            if pp.scheme == "https":
                conn = http.client.HTTPSConnection(phost, pport, timeout=timeout, context=ssl_ctx)
            else:
                conn = http.client.HTTPConnection(phost, pport, timeout=timeout)
            if scheme == "https":
                conn.set_tunnel(host, port)
            return conn
    if scheme == "https":
        return http.client.HTTPSConnection(host, port, timeout=timeout, context=ssl_ctx)
    return http.client.HTTPConnection(host, port, timeout=timeout)


def _is_strong_etag(etag: Optional[str]) -> bool:
    return bool(etag) and not etag.lstrip().startswith("W/")


def _parse_content_range(value: str):
    """Parse `bytes START-END/TOTAL`; returns (start, end, total|None)."""
    m = re.match(r"\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*$", value or "", re.I)
    if not m:
        return None
    total = None if m.group(3) == "*" else int(m.group(3))
    return int(m.group(1)), int(m.group(2)), total


def _effective_chunk(limiter: Optional[RateLimiter], default_chunk: int = CHUNK) -> int:
    """Keep chunk reads small enough that pause/cancel reacts promptly under low limits."""
    if limiter is not None and limiter.rate > 0:
        return max(512, min(default_chunk, limiter.rate // 4 or 512))
    return default_chunk


def _wait_if_paused(stop_event, pause_event) -> None:
    if stop_event is not None and stop_event.is_set():
        raise _Canceled()
    if pause_event is not None:
        while pause_event.is_set():
            time.sleep(0.05)
            if stop_event is not None and stop_event.is_set():
                raise _Canceled()


def _headers_for_url(url: str, base_headers: Optional[dict], auth=None) -> dict:
    hdrs = auth.headers_for(url, base_headers) if (auth is not None and hasattr(auth, "headers_for")) else dict(base_headers or {})
    hdrs.setdefault("User-Agent", "OpenDL/0.1")
    return hdrs


def _request_with_redirects(url: str, req_headers_fn, timeout: int, *, redirect_guard=None, auth=None, max_hops: int = 8):
    """Open an HTTP(S) GET response, following safe redirects."""
    cur_url = url
    for _ in range(max_hops + 1):
        scheme, host, port, path = _split_host(cur_url)
        hdrs = req_headers_fn(cur_url)
        conn = _open_conn(scheme, host, port, timeout, auth=auth, url=cur_url)
        try:
            # When using HTTP proxy for plain HTTP, send absolute-URI target.
            target = cur_url if (scheme == "http" and getattr(conn, "_tunnel_host", None) is None and auth is not None and hasattr(auth, "proxy_for") and auth.proxy_for(cur_url) and not is_loopback_host(host)) else path
            conn.request("GET", target, headers=hdrs)
            resp = conn.getresponse()
            if resp.status in _REDIRECT_CODES:
                loc = resp.getheader("Location")
                conn.close()
                if not loc:
                    raise DownloadError(f"HTTP {resp.status} redirect without Location")
                nxt = urljoin(cur_url, loc)
                if redirect_guard is not None and not redirect_guard(nxt):
                    raise DownloadError(f"blocked redirect: {nxt}")
                cur_url = nxt
                continue
            return conn, resp, cur_url
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            raise
    raise DownloadError(f"too many redirects for {url}")


def _http_get_range(url, start, end, base_headers, timeout, sink, limiter, progress,
                    total, counter, lock, stop_event, pause_event, retries, chunk=CHUNK,
                    domain_limiter=None, expected_total=None, if_range=None,
                    redirect_guard=None, auth=None):
    """Download bytes [start, end] (inclusive), appending to open binary file `sink`."""
    initial_pos = sink.tell()
    written = 0
    last_err = None
    strong_if_range = if_range if _is_strong_etag(if_range) else None

    for attempt in range(max(1, retries)):
        _wait_if_paused(stop_event, pause_event)
        cur_start = start + written
        if cur_start > end:
            return
        conn = None
        try:
            def _make_hdrs(u: str) -> dict:
                h = _headers_for_url(u, base_headers, auth=auth)
                h["Range"] = f"bytes={cur_start}-{end}"
                if strong_if_range:
                    h["If-Range"] = strong_if_range
                return h

            conn, resp, active_url = _request_with_redirects(
                url, _make_hdrs, timeout, redirect_guard=redirect_guard, auth=auth
            )
            if resp.status == 200:
                raise DownloadError("server ignored Range request (HTTP 200)")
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

            remaining = end - cur_start + 1
            while remaining > 0:
                _wait_if_paused(stop_event, pause_event)
                read_sz = min(_effective_chunk(limiter, chunk), remaining)
                block = resp.read(read_sz)
                if not block:
                    break
                sink.write(block)
                sink.flush()
                written += len(block)
                remaining -= len(block)
                if limiter.acquire(len(block), stop_event=stop_event, pause_event=pause_event) is False:
                    raise _Canceled()
                if domain_limiter is not None:
                    domain_limiter.acquire(active_url, len(block), stop_event=stop_event, pause_event=pause_event)
                with lock:
                    counter[0] += len(block)
                    if progress:
                        progress(counter[0], total)
            if remaining > 0:
                raise DownloadError(f"short range body: {remaining} bytes missing for {cur_start}-{end}")
            return
        except _Canceled:
            raise
        except Exception as e:  # noqa
            last_err = e
            if sink.tell() < initial_pos:
                try:
                    sink.seek(initial_pos)
                    sink.truncate()
                except OSError:
                    pass
            time.sleep(min(0.5 * (attempt + 1), 3.0))
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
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
    ) -> str:
        dest = os.path.abspath(dest)
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        base_headers = dict(headers or {})
        info = probe(url, headers=base_headers, timeout=timeout, redirect_guard=redirect_guard, auth=auth)
        if info.blocked_redirect:
            raise DownloadError(f"blocked redirect: {info.blocked_redirect}")
        if info.final_url:
            url = info.final_url
        total = info.size if info.size >= 0 else 0
        connections = max(1, int(connections))
        limiter = limiter or RateLimiter(speed_limit)

        parts_dir = dest + ".opendl-parts"
        meta_path = dest + ".opendl"
        part_path = dest + ".part"

        def canceled():
            return stop_event is not None and stop_event.is_set()

        # ---------- multi-segment path ----------
        use_multi = total >= max(CHUNK * 2, 1024) and info.supports_ranges and connections > 1
        if use_multi:
            nseg = min(connections, total)
            seg_len = (total + nseg - 1) // nseg
            segments = []
            for i in range(nseg):
                s = i * seg_len
                e = min(total - 1, s + seg_len - 1)
                if s > e:
                    break
                segments.append((s, e))
            meta = {"url": url, "total": total, "segments": [list(x) for x in segments], "etag": info.etag}
            # Discard partial data if URL, size, ETag, or segment layout changed.
            old = None
            try:
                with open(meta_path, "r") as f:
                    old = json.load(f)
            except (OSError, ValueError):
                old = None
            if old is not None and (
                old.get("url") != url
                or int(old.get("total") or 0) != total
                or (info.etag and old.get("etag") and old.get("etag") != info.etag)
                or (old.get("segments") and old.get("segments") != meta["segments"])
            ):
                shutil.rmtree(parts_dir, ignore_errors=True)
            elif old is None and os.path.isdir(parts_dir):
                shutil.rmtree(parts_dir, ignore_errors=True)
            os.makedirs(parts_dir, exist_ok=True)
            try:
                with open(meta_path, "w") as f:
                    json.dump(meta, f)
            except OSError:
                pass

            counter = [0]
            lock = threading.Lock()
            for idx, (s, e) in enumerate(segments):
                segfile = os.path.join(parts_dir, f"seg_{idx:06d}")
                have = os.path.getsize(segfile) if os.path.exists(segfile) else 0
                counter[0] += min(have, e - s + 1)
            if progress:
                progress(counter[0], total)

            errors = []

            def worker(idx, s, e):
                segfile = os.path.join(parts_dir, f"seg_{idx:06d}")
                want = e - s + 1
                have = os.path.getsize(segfile) if os.path.exists(segfile) else 0
                if have > want:
                    with open(segfile, "r+b") as f:
                        f.truncate(want)
                    have = want
                if have == want:
                    return
                rs = s + have
                try:
                    with open(segfile, "ab") as sink:
                        _http_get_range(
                            url, rs, e, base_headers, timeout, sink, limiter, progress,
                            total, counter, lock, stop_event, pause_event, retries,
                            domain_limiter=domain_limiter, expected_total=total,
                            if_range=info.etag, redirect_guard=redirect_guard, auth=auth,
                        )
                except _Canceled:
                    return
                except Exception as exc:  # noqa
                    with lock:
                        errors.append(exc)
                    return

            threads = []
            try:
                for idx, (s, e) in enumerate(segments):
                    t = threading.Thread(target=worker, args=(idx, s, e), daemon=True)
                    t.start()
                    threads.append(t)
                for t in threads:
                    t.join()
            except _Canceled:
                pass

            if canceled():
                raise DownloadError("canceled")
            if errors:
                raise DownloadError(f"segment errors: {errors[0]}")

            fd, tmp_assemble = tempfile.mkstemp(prefix=".opendl-assemble-", dir=os.path.dirname(dest) or ".")
            os.close(fd)
            try:
                with open(tmp_assemble, "wb") as out:
                    for idx in range(len(segments)):
                        segfile = os.path.join(parts_dir, f"seg_{idx:06d}")
                        with open(segfile, "rb") as sf:
                            for block in iter(lambda: sf.read(1024 * 1024), b""):
                                out.write(block)
                got = os.path.getsize(tmp_assemble)
                if total and got != total:
                    raise DownloadError(f"size mismatch: got {got}, expected {total}")
                if checksum:
                    actual_sum = file_checksum(tmp_assemble, checksum_type)
                    if actual_sum.lower() != checksum.lower():
                        shutil.rmtree(parts_dir, ignore_errors=True)
                        try:
                            os.remove(meta_path)
                        except OSError:
                            pass
                        raise DownloadError(
                            f"checksum mismatch ({checksum_type}): got {actual_sum}, expected {checksum}")
                os.replace(tmp_assemble, dest)
            finally:
                if os.path.exists(tmp_assemble):
                    try:
                        os.remove(tmp_assemble)
                    except OSError:
                        pass
            shutil.rmtree(parts_dir, ignore_errors=True)
            if os.path.exists(meta_path):
                try:
                    os.remove(meta_path)
                except OSError:
                    pass

        # ---------- single-stream path ----------
        else:
            old_meta = None
            try:
                with open(meta_path, "r") as f:
                    old_meta = json.load(f)
            except (OSError, ValueError):
                old_meta = None
            if old_meta is not None and (
                old_meta.get("url") != url
                or (total and int(old_meta.get("total") or 0) != total)
                or (info.etag and old_meta.get("etag") and old_meta.get("etag") != info.etag)
            ):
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
            try:
                with open(meta_path, "w") as f:
                    json.dump({"url": url, "total": total, "etag": info.etag}, f)
            except OSError:
                pass

            existing = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            if total and existing > total:
                with open(part_path, "r+b") as f:
                    f.truncate(total)
                existing = total
            lock = threading.Lock()
            if progress:
                progress(existing, total)
            last_err = None
            ok = False
            for attempt in range(max(1, retries)):
                conn = None
                try:
                    _wait_if_paused(stop_event, pause_event)
                    start = os.path.getsize(part_path) if os.path.exists(part_path) else 0
                    counter = [start]
                    mode = "ab"

                    def _make_hdrs(u: str) -> dict:
                        h = _headers_for_url(u, base_headers, auth=auth)
                        if start > 0:
                            h["Range"] = f"bytes={start}-"
                            if _is_strong_etag(info.etag):
                                h["If-Range"] = info.etag
                        return h

                    conn, resp, active_url = _request_with_redirects(
                        url, _make_hdrs, timeout, redirect_guard=redirect_guard, auth=auth
                    )
                    if resp.status == 416:
                        if total and start == total:
                            ok = True
                            break
                        try:
                            os.remove(part_path)
                        except OSError:
                            pass
                        # Retry immediately from byte 0 without wasting the download if possible.
                        if attempt + 1 < max(1, retries):
                            continue
                        raise DownloadError("HTTP 416: invalid partial range")
                    if resp.status not in (200, 206):
                        raise DownloadError(f"HTTP {resp.status}")

                    cl_hdr = resp.headers.get("Content-Length")
                    expected_resp_len = int(cl_hdr) if (cl_hdr and cl_hdr.isdigit()) else None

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

                    remaining = (total - start) if total else None
                    resp_read = 0
                    with open(part_path, mode) as sink:
                        while remaining is None or remaining > 0:
                            _wait_if_paused(stop_event, pause_event)
                            eff_chunk = _effective_chunk(limiter, CHUNK)
                            n = eff_chunk if remaining is None else min(eff_chunk, remaining)
                            block = resp.read(n)
                            if not block:
                                break
                            sink.write(block)
                            resp_read += len(block)
                            if limiter.acquire(len(block), stop_event=stop_event, pause_event=pause_event) is False:
                                raise _Canceled()
                            if domain_limiter is not None:
                                domain_limiter.acquire(active_url, len(block), stop_event=stop_event, pause_event=pause_event)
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
                except _Canceled:
                    raise
                except Exception as e:  # noqa
                    last_err = e
                    time.sleep(min(0.5 * (attempt + 1), 3.0))
                finally:
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
            if canceled():
                raise DownloadError("canceled")
            if not ok:
                raise DownloadError(f"download failed after {retries} retries: {last_err}")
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
