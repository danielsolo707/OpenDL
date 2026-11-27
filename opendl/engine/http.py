"""Pure-Python multi-segment HTTP(S) downloader with resume, speed limit, retries, checksum."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import tempfile
import threading
import time
from typing import Optional
from urllib.parse import urlparse

from ..probe import probe, sanitize_filename
from ..ratelimit import RateLimiter

CHUNK = 65536


class DownloadError(Exception):
    pass


class _Canceled(Exception):
    pass


def _hasher(kind: str):
    kind = (kind or "sha256").lower()
    if kind in ("md5",):
        return hashlib.md5()
    if kind in ("sha1",):
        return hashlib.sha1()
    if kind in ("sha512",):
        return hashlib.sha512()
    return hashlib.sha256()


def file_checksum(path: str, kind: str = "sha256") -> str:
    h = _hasher(kind)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _split_host(url: str):
    p = urlparse(url)
    scheme = p.scheme or "http"
    host = p.hostname or ""
    port = p.port or (443 if scheme == "https" else 80)
    path = p.path or "/"
    if p.query:
        path += "?" + p.query
    return scheme, host, port, path


def _open_conn(scheme: str, host: str, port: int, timeout: int):
    if scheme == "https":
        return http.client.HTTPSConnection(host, port, timeout=timeout)
    return http.client.HTTPConnection(host, port, timeout=timeout)


def _http_get_range(url, start, end, headers, timeout, sink, limiter, progress,
                    total, counter, lock, stop_event, pause_event, retries, chunk=CHUNK, domain_limiter=None):
    """Download bytes [start, end] (inclusive) appending to open binary file `sink` at current pos."""
    scheme, host, port, path = _split_host(url)
    hdrs = dict(headers or {})
    hdrs["Range"] = f"bytes={start}-{end}"
    hdrs.setdefault("User-Agent", "OpenDL/0.1")
    last_err = None
    for attempt in range(max(1, retries)):
        try:
            conn = _open_conn(scheme, host, port, timeout)
            conn.request("GET", path, headers=hdrs)
            resp = conn.getresponse()
            if resp.status not in (200, 206):
                raise DownloadError(f"HTTP {resp.status} for range {start}-{end}")
            while True:
                if stop_event is not None and stop_event.is_set():
                    raise _Canceled()
                if pause_event is not None:
                    while pause_event.is_set():
                        time.sleep(0.05)
                        if stop_event is not None and stop_event.is_set():
                            raise _Canceled()
                block = resp.read(chunk)
                if not block:
                    break
                sink.write(block)
                sink.flush()
                limiter.acquire(len(block))
                if domain_limiter is not None:
                    domain_limiter.acquire(url, len(block))
                with lock:
                    counter[0] += len(block)
                    if progress:
                        progress(counter[0], total)
            conn.close()
            return
        except _Canceled:
            raise
        except Exception as e:  # noqa
            last_err = e
            time.sleep(min(0.5 * (attempt + 1), 3.0))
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
    ) -> str:
        dest = os.path.abspath(dest)
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        if auth is not None and hasattr(auth, "headers_for"):
            headers = auth.headers_for(url, headers)
        info = probe(url, headers=headers, timeout=timeout, redirect_guard=redirect_guard)
        if info.final_url:
            url = info.final_url  # follow redirects probed by `probe`
        total = info.size if info.size >= 0 else 0
        connections = max(1, int(connections))
        limiter = RateLimiter(speed_limit)

        parts_dir = dest + ".opendl-parts"
        meta_path = dest + ".opendl"
        part_path = dest + ".part"

        def canceled():
            return stop_event is not None and stop_event.is_set()

        # ---------- multi-segment path ----------
        use_multi = total >= max(CHUNK * 2, 1024) and info.supports_ranges and connections > 1
        if use_multi:
            os.makedirs(parts_dir, exist_ok=True)
            nseg = min(connections, total)
            seg_len = (total + nseg - 1) // nseg
            segments = []
            for i in range(nseg):
                s = i * seg_len
                e = min(total - 1, s + seg_len - 1)
                if s > e:
                    break
                segments.append((s, e))
            meta = {"url": url, "total": total, "segments": segments}
            try:
                with open(meta_path, "w") as f:
                    json.dump(meta, f)
            except OSError:
                pass

            counter = [0]
            lock = threading.Lock()
            # account already-downloaded segment bytes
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
                if have >= want:
                    return
                # clamp any over-long seg
                if have > want:
                    with open(segfile, "r+b") as f:
                        f.truncate(want)
                    have = want
                    return
                rs = s + have
                with lock:
                    counter[0] -= have  # recount precisely; we re-add as we write
                # NOTE: pre-counted above; adjust
                with lock:
                    counter[0] += have
                try:
                    with open(segfile, "ab") as sink:
                        _http_get_range(url, rs, e, headers, timeout, sink, limiter, progress,
                                        total, counter, lock, stop_event, pause_event, retries, domain_limiter=domain_limiter)
                except _Canceled:
                    raise
                except Exception as e:  # noqa
                    with lock:
                        errors.append(e)
                    raise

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

            # assemble
            fd, tmp_assemble = tempfile.mkstemp(prefix=".opendl-assemble-", dir=os.path.dirname(dest) or ".")
            os.close(fd)
            try:
                with open(tmp_assemble, "wb") as out:
                    for idx in range(len(segments)):
                        segfile = os.path.join(parts_dir, f"seg_{idx:06d}")
                        with open(segfile, "rb") as sf:
                            for block in iter(lambda: sf.read(1024 * 1024), b""):
                                out.write(block)
                # verify size
                got = os.path.getsize(tmp_assemble)
                if total and got != total:
                    raise DownloadError(f"size mismatch: got {got}, expected {total}")
                os.replace(tmp_assemble, dest)
            finally:
                if os.path.exists(tmp_assemble):
                    try:
                        os.remove(tmp_assemble)
                    except OSError:
                        pass
            # cleanup parts
            try:
                for idx in range(len(segments)):
                    segfile = os.path.join(parts_dir, f"seg_{idx:06d}")
                    if os.path.exists(segfile):
                        os.remove(segfile)
                os.rmdir(parts_dir)
                if os.path.exists(meta_path):
                    os.remove(meta_path)
            except OSError:
                pass

        # ---------- single-stream path ----------
        else:
            existing = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            scheme, host, port, path = _split_host(url)
            hdrs = dict(headers or {})
            if auth is not None and hasattr(auth, "headers_for"):
                hdrs = auth.headers_for(url, hdrs)
            hdrs.setdefault("User-Agent", "OpenDL/0.1")
            lock = threading.Lock()
            if progress:
                progress(existing, total)
            last_err = None
            ok = False
            for attempt in range(max(1, retries)):
                try:
                    if canceled():
                        raise _Canceled()
                    start = os.path.getsize(part_path) if os.path.exists(part_path) else 0
                    counter = [start]
                    req_hdrs = dict(hdrs)
                    mode = "ab"
                    if start > 0:
                        req_hdrs["Range"] = f"bytes={start}-"
                    conn = _open_conn(scheme, host, port, timeout)
                    conn.request("GET", path, headers=req_hdrs)
                    resp = conn.getresponse()
                    if resp.status == 416:  # range not satisfiable -> already complete
                        conn.close()
                        ok = True
                        break
                    if resp.status not in (200, 206):
                        raise DownloadError(f"HTTP {resp.status}")
                    if resp.status == 200 and start > 0:
                        # server ignored Range; restart file
                        mode = "wb"
                        counter[0] = 0
                    with open(part_path, mode) as sink:
                        while True:
                            if canceled():
                                raise _Canceled()
                            if pause_event is not None:
                                while pause_event.is_set():
                                    time.sleep(0.05)
                                    if canceled():
                                        raise _Canceled()
                            block = resp.read(CHUNK)
                            if not block:
                                break
                            sink.write(block)
                            limiter.acquire(len(block))
                            with lock:
                                counter[0] += len(block)
                                if progress:
                                    progress(counter[0], total)
                    conn.close()
                    ok = True
                    break
                except _Canceled:
                    raise
                except Exception as e:  # noqa
                    last_err = e
                    time.sleep(min(0.5 * (attempt + 1), 3.0))
            if canceled():
                raise DownloadError("canceled")
            if not ok:
                raise DownloadError(f"download failed after {retries} retries: {last_err}")
            # verify size if known
            if total and os.path.getsize(part_path) != total:
                raise DownloadError(f"size mismatch: got {os.path.getsize(part_path)}, expected {total}")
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
                raise DownloadError(f"final size mismatch: {actual} != {total}")
        if checksum:
            got = file_checksum(dest, checksum_type)
            if got.lower() != checksum.lower():
                raise DownloadError(f"checksum mismatch ({checksum_type}): got {got}, expected {checksum}")
        return dest






