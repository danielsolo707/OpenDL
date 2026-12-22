"""Pure-Python native HLS/M3U8 streaming engine (zero external dependencies).

Supports:
- Master playlists (#EXT-X-STREAM-INF) with automatic highest-bandwidth variant selection
- Media playlists (#EXTINF), fMP4 init segments (#EXT-X-MAP), and #EXT-X-BYTERANGE
- Concurrent segment downloading with pause/cancel, rate limits, proxy, redirect_guard, and policy caps
- Resumable per-segment caching in `<dest>.hls-parts/`
- Optional lossless `ffmpeg` remux when available and requested, else atomic concatenation
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from ..core.errors import ChecksumMismatchError, DownloadError, DownloadPaused, file_checksum, validate_checksum_type
from ..core.fsutil import check_disk_space_and_writable, quarantine_file, replace_with_retry
from ..core.probe import build_browser_headers
from ..core.ratelimit import RateLimiter
from ..core.transfer import make_transfer_snapshot
from .http import (
    CHUNK,
    _Canceled,
    _PermanentHttpError,
    _PERMANENT_HTTP_ERRORS,
    _TRANSIENT_HTTP_ERRORS,
    _RetryableHttpError,
    _abort_if_needed,
    _acquire_primary_lease,
    _close_conn_now,
    _effective_chunk,
    _headers_for_url,
    _is_permanent_os_error,
    _parse_retry_after,
    _release_lease,
    _request_with_redirects,
    _retry_delay,
    _sleep_interruptible,
)

_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


def is_hls_url(url: str) -> bool:
    try:
        path = (urlparse(url).path or "").lower()
    except Exception:
        return False
    return path.endswith(".m3u8") or path.endswith(".m3u")


def _parse_attr_list(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in _ATTR_RE.findall(raw or ""):
        v = v.strip()
        if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            v = v[1:-1]
        out[k.upper()] = v
    return out


def _parse_byterange(spec: str, prev_end: Optional[int]) -> tuple[int, int]:
    """Parse HLS BYTERANGE `length[@offset]` -> inclusive `(start, end)`."""
    s = (spec or "").strip()
    if "@" in s:
        len_s, off_s = s.split("@", 1)
        length = int(len_s.strip())
        start = int(off_s.strip())
    else:
        length = int(s)
        start = (prev_end + 1) if prev_end is not None else 0
    if length <= 0 or start < 0:
        raise DownloadError(f"invalid HLS byte range: {spec!r}")
    return start, start + length - 1


def parse_m3u8(text: str, base_url: str) -> dict:
    """Parse an HLS master or media playlist into structured metadata."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("#EXTM3U"):
        raise DownloadError("invalid HLS playlist: missing #EXTM3U header")

    variants: list[dict] = []
    segments: list[dict] = []
    init_map: Optional[dict] = None
    encryption: Optional[dict] = None

    pending_stream_inf: Optional[dict] = None
    pending_duration: Optional[float] = None
    pending_byterange: Optional[str] = None
    last_br_end: Optional[int] = None
    last_br_uri: Optional[str] = None

    is_endlist = False
    for line in lines[1:]:
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = _parse_attr_list(line.split(":", 1)[1])
            bw = 0
            try:
                bw = int(attrs.get("BANDWIDTH") or attrs.get("AVERAGE-BANDWIDTH") or "0")
            except ValueError:
                bw = 0
            pending_stream_inf = {
                "bandwidth": bw,
                "resolution": attrs.get("RESOLUTION"),
                "codecs": attrs.get("CODECS"),
            }
        elif line.startswith("#EXT-X-MAP:"):
            attrs = _parse_attr_list(line.split(":", 1)[1])
            uri = attrs.get("URI")
            if uri:
                br = None
                if attrs.get("BYTERANGE"):
                    br = _parse_byterange(attrs["BYTERANGE"], None)
                init_map = {"uri": urljoin(base_url, uri), "byte_range": br}
        elif line.startswith("#EXT-X-KEY:"):
            attrs = _parse_attr_list(line.split(":", 1)[1])
            method = (attrs.get("METHOD") or "NONE").upper()
            if method != "NONE":
                encryption = {
                    "method": method,
                    "uri": urljoin(base_url, attrs["URI"]) if attrs.get("URI") else None,
                    "iv": attrs.get("IV"),
                }
        elif line.startswith("#EXTINF:"):
            raw_dur = line.split(":", 1)[1].split(",", 1)[0].strip()
            try:
                pending_duration = float(raw_dur)
            except ValueError:
                pending_duration = 0.0
        elif line.startswith("#EXT-X-BYTERANGE:"):
            pending_byterange = line.split(":", 1)[1].strip()
        elif line.startswith("#EXT-X-ENDLIST"):
            is_endlist = True
        elif line.startswith("#"):
            continue
        else:
            resolved = urljoin(base_url, line)
            if pending_stream_inf is not None:
                entry = dict(pending_stream_inf)
                entry["uri"] = resolved
                variants.append(entry)
                pending_stream_inf = None
            else:
                br = None
                if pending_byterange is not None:
                    prev_e = last_br_end if (last_br_uri == resolved) else None
                    br = _parse_byterange(pending_byterange, prev_e)
                    last_br_end = br[1]
                    last_br_uri = resolved
                    pending_byterange = None
                else:
                    last_br_end = None
                    last_br_uri = None
                segments.append({
                    "uri": resolved,
                    "duration": pending_duration or 0.0,
                    "byte_range": br,
                })
                pending_duration = None

    if variants:
        return {"kind": "master", "variants": variants}
    return {
        "kind": "media",
        "init_map": init_map,
        "segments": segments,
        "encryption": encryption,
        "is_live": not is_endlist,
    }


class HlsEngine:
    """Native pure-stdlib HLS/M3U8 downloader."""

    name = "hls"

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
        release_on_pause: bool = False,
        on_probe=None,
        on_retry=None,
        on_telemetry=None,
        max_bytes: Optional[int] = None,
        byte_budget_check=None,
        connection_governor=None,
        job_id: Optional[str] = None,
        browser_headers: bool = False,
        remux: bool = False,
        **_ignored,
    ) -> str:
        if checksum:
            validate_checksum_type(checksum_type)
        dest = os.path.abspath(dest)
        if os.path.splitext(dest)[1].lower() in (".m3u8", ".m3u"):
            dest = os.path.splitext(dest)[0] + ".ts"
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        ok_sp, sp_err = check_disk_space_and_writable(os.path.dirname(dest) or ".", required_bytes=0)
        if not ok_sp:
            raise DownloadError(sp_err or "destination directory unavailable")

        base_headers = dict(headers or {})
        if browser_headers:
            base_headers = build_browser_headers(url, existing=base_headers)

        limiter = limiter or RateLimiter(speed_limit)
        max_attempts = 1 + max(0, int(retries))
        workers = max(1, min(int(connections or 4), 16))

        conn_lock = threading.Lock()
        active_conns: set = set()
        done_ev = threading.Event()

        def canceled() -> bool:
            return stop_event is not None and stop_event.is_set()

        def paused() -> bool:
            return release_on_pause and pause_event is not None and pause_event.is_set()

        eff_stop = stop_event
        if release_on_pause and pause_event is not None:
            class _PauseOrStopH:
                def is_set(self):
                    return (stop_event is not None and stop_event.is_set()) or pause_event.is_set()
                def wait(self, t=0):
                    import time as _t
                    _t.sleep(min(0.05, t))
            eff_stop = _PauseOrStopH()

        def _watcher():
            while not done_ev.wait(0.06):
                if canceled() or paused():
                    with conn_lock:
                        snap = list(active_conns)
                    for c in snap:
                        _close_conn_now(c, active_conns, conn_lock)

        wt = threading.Thread(target=_watcher, daemon=True)
        wt.start()

        def _fetch_bytes(target_url: str, *, byte_range: Optional[tuple[int, int]] = None, limit_bytes: bool = True) -> tuple[bytes, str]:
            last_err: Optional[Exception] = None
            for attempt in range(max_attempts):
                _abort_if_needed(stop_event, pause_event, release_on_pause)
                conn = None
                lease = None
                try:
                    lease = _acquire_primary_lease(
                        connection_governor, target_url, job_id=job_id,
                        stop_event=stop_event, pause_event=pause_event,
                        release_on_pause=release_on_pause,
                    )

                    def _hdrs(u: str, *, initial_url: Optional[str] = None) -> dict:
                        h = _headers_for_url(u, base_headers, auth=auth, initial_url=initial_url or target_url)
                        if byte_range is not None:
                            h["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
                        return h

                    conn, resp, final_url = _request_with_redirects(
                        target_url, _hdrs, timeout,
                        redirect_guard=redirect_guard, auth=auth,
                        proxy_mode=proxy_mode, proxy_url=proxy_url,
                        stop_event=stop_event, pause_event=pause_event,
                        release_on_pause=release_on_pause,
                        active_conns=active_conns, conn_lock=conn_lock,
                    )
                    if resp.status in _PERMANENT_HTTP_ERRORS:
                        raise _PermanentHttpError(f"HTTP {resp.status} fetching {target_url}")
                    if resp.status in _TRANSIENT_HTTP_ERRORS:
                        ra = _parse_retry_after(resp.headers.get("Retry-After"))
                        raise _RetryableHttpError(f"HTTP {resp.status} fetching {target_url}", status=resp.status, retry_after=ra)
                    if resp.status not in (200, 206):
                        raise DownloadError(f"HTTP {resp.status} fetching {target_url}")

                    buf = bytearray()
                    while True:
                        _abort_if_needed(stop_event, pause_event, release_on_pause)
                        sz = _effective_chunk(limiter, CHUNK)
                        chunk = resp.read(sz)
                        if not chunk:
                            break
                        buf.extend(chunk)
                        if limit_bytes:
                            if limiter.acquire(len(chunk), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                                _abort_if_needed(stop_event, pause_event, release_on_pause)
                                raise _Canceled()
                            if domain_limiter is not None:
                                if domain_limiter.acquire(final_url, len(chunk), stop_event=eff_stop, pause_event=None if release_on_pause else pause_event) is False:
                                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                                    raise _Canceled()
                    return bytes(buf), final_url
                except (_Canceled, DownloadPaused, _PermanentHttpError):
                    raise
                except Exception as exc:
                    if _is_permanent_os_error(exc):
                        raise _PermanentHttpError(str(exc)) from exc
                    _abort_if_needed(stop_event, pause_event, release_on_pause)
                    last_err = exc
                    if attempt + 1 < max_attempts:
                        if on_retry is not None:
                            try:
                                on_retry(attempt + 1, exc)
                            except Exception:
                                pass
                        _sleep_interruptible(_retry_delay(attempt, exc), stop_event, pause_event, release_on_pause)
                finally:
                    _close_conn_now(conn, active_conns, conn_lock)
                    _release_lease(lease)
            raise DownloadError(f"HLS fetch failed for {target_url}: {last_err}")

        parts_dir = dest + ".hls-parts"
        try:
            raw_pl, pl_url = _fetch_bytes(url, limit_bytes=False)
            parsed = parse_m3u8(raw_pl.decode("utf-8", errors="replace"), pl_url)
            if parsed["kind"] == "master":
                variants = parsed["variants"]
                if not variants:
                    raise DownloadError("HLS master playlist contains no variants")
                best = max(variants, key=lambda v: v.get("bandwidth", 0))
                if redirect_guard is not None and not redirect_guard(best["uri"]):
                    raise DownloadError(f"blocked redirect: {best['uri']}")
                raw_media, media_url = _fetch_bytes(best["uri"], limit_bytes=False)
                parsed = parse_m3u8(raw_media.decode("utf-8", errors="replace"), media_url)

            if parsed.get("encryption"):
                enc_method = parsed["encryption"].get("method")
                raise DownloadError(f"encrypted HLS stream ({enc_method}) is not supported by native HLS engine; use yt-dlp backend")

            items: list[dict] = []
            if parsed.get("init_map"):
                items.append(parsed["init_map"])
            items.extend(parsed.get("segments") or [])
            if not items:
                raise DownloadError("HLS media playlist contains no segments")

            os.makedirs(parts_dir, exist_ok=True)
            prog_lock = threading.Lock()
            downloaded_bytes = [0]
            completed_segs = [0]
            total_segs = len(items)
            seg_states = ["idle"] * total_segs
            is_live_hls = bool(parsed.get("is_live"))
            last_hls_tele = [0.0]
            hls_host = urlparse(pl_url).hostname or ""

            def _emit_hls_tele(*, force: bool = False) -> None:
                if on_telemetry is None:
                    return
                now_t = time.monotonic()
                if not force and (now_t - last_hls_tele[0]) < 0.15:
                    return
                last_hls_tele[0] = now_t
                with prog_lock:
                    done_b = downloaded_bytes[0]
                    done_s = completed_segs[0]
                    avg_seg = max(1, done_b // done_s) if done_s > 0 else 1
                    est_tot = avg_seg * total_segs if done_s > 0 else total_segs
                    unit = avg_seg if done_s > 0 else 1
                    spans_h: list[list[Any]] = []
                    active_conns_h: list[dict[str, Any]] = []
                    act_n = 0
                    for s_idx, st_s in enumerate(seg_states):
                        s_off = s_idx * unit
                        e_off = s_off + unit - 1
                        d_off = unit if st_s == "done" else 0
                        spans_h.append([s_off, d_off, e_off, st_s])
                        if st_s == "downloading":
                            act_n += 1
                            active_conns_h.append({
                                "id": s_idx + 1,
                                "state": "downloading",
                                "start": s_off,
                                "end": e_off,
                                "downloaded": 0,
                                "total": unit,
                                "speed": 0.0,
                                "host": hls_host,
                                "retries": 0,
                                "note": f"HLS segment {s_idx + 1}/{total_segs}",
                            })
                note = (
                    f"Live HLS playlist ({done_s}/{total_segs} segments — no #EXT-X-ENDLIST)"
                    if is_live_hls
                    else f"HLS VOD ({done_s}/{total_segs} segments)"
                )
                try:
                    on_telemetry(make_transfer_snapshot(
                        mode="hls",
                        total=est_tot,
                        downloaded=done_b if done_s > 0 else 0,
                        allocated_bytes=done_b,
                        max_connections=workers,
                        active_connections=act_n,
                        supports_ranges=True,
                        single_reason=None,
                        spans=spans_h,
                        connections=active_conns_h,
                        state_note=note,
                    ))
                except Exception:
                    pass

            def _estimated_total(cur_b: int, done_s: int) -> int:
                if done_s <= 0 or cur_b <= 0:
                    return 0
                if done_s >= total_segs:
                    return cur_b
                return max(cur_b, int(round((cur_b / float(done_s)) * total_segs)))

            def _download_one(idx: int, item: dict) -> str:
                seg_path = os.path.join(parts_dir, f"{idx:06d}.seg")
                if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
                    sz = os.path.getsize(seg_path)
                    with prog_lock:
                        downloaded_bytes[0] += sz
                        completed_segs[0] += 1
                        seg_states[idx] = "done"
                        cur_b = downloaded_bytes[0]
                        done_s = completed_segs[0]
                    if max_bytes is not None and max_bytes > 0 and cur_b > max_bytes:
                        raise _PermanentHttpError(f"download exceeded policy limit of {max_bytes} bytes")
                    if byte_budget_check is not None:
                        byte_budget_check(cur_b, sz)
                    if progress:
                        progress(cur_b, _estimated_total(cur_b, done_s))
                    _emit_hls_tele(force=False)
                    return seg_path

                seg_url = item["uri"]
                if redirect_guard is not None and not redirect_guard(seg_url):
                    raise _PermanentHttpError(f"blocked redirect: {seg_url}")
                with prog_lock:
                    seg_states[idx] = "downloading"
                _emit_hls_tele(force=False)
                data, _ = _fetch_bytes(seg_url, byte_range=item.get("byte_range"), limit_bytes=True)
                with prog_lock:
                    downloaded_bytes[0] += len(data)
                    completed_segs[0] += 1
                    seg_states[idx] = "done"
                    cur_b = downloaded_bytes[0]
                    done_s = completed_segs[0]
                if max_bytes is not None and max_bytes > 0 and cur_b > max_bytes:
                    raise _PermanentHttpError(f"download exceeded policy limit of {max_bytes} bytes")
                if byte_budget_check is not None:
                    byte_budget_check(cur_b, len(data))
                tmp_seg = seg_path + ".tmp"
                with open(tmp_seg, "wb") as f:
                    f.write(data)
                replace_with_retry(tmp_seg, seg_path)
                if progress:
                    progress(cur_b, _estimated_total(cur_b, done_s))
                _emit_hls_tele(force=False)
                return seg_path

            seg_paths: list[Optional[str]] = [None] * total_segs
            with ThreadPoolExecutor(max_workers=workers) as ex:
                fut_map = {ex.submit(_download_one, i, item): i for i, item in enumerate(items)}
                for fut in as_completed(fut_map):
                    idx = fut_map[fut]
                    seg_paths[idx] = fut.result()

            if canceled():
                raise DownloadError("canceled")
            if paused():
                raise DownloadPaused("paused")

            # Assemble segments atomically in playlist order
            part_out = dest + ".part"
            total_written = 0
            with open(part_out, "wb") as out_f:
                for sp in seg_paths:
                    assert sp is not None
                    with open(sp, "rb") as in_f:
                        while True:
                            blk = in_f.read(256 * 1024)
                            if not blk:
                                break
                            out_f.write(blk)
                            total_written += len(blk)

            if remux and shutil.which("ffmpeg") and os.path.splitext(dest)[1].lower() in (".mp4", ".mkv", ".mov"):
                remux_tmp = dest + ".remux" + os.path.splitext(dest)[1]
                proc = subprocess.run(
                    ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", part_out, "-c", "copy", remux_tmp],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=300,
                    check=False,
                )
                if proc.returncode == 0 and os.path.exists(remux_tmp) and os.path.getsize(remux_tmp) > 0:
                    replace_with_retry(remux_tmp, part_out)
                else:
                    try:
                        if os.path.exists(remux_tmp):
                            os.remove(remux_tmp)
                    except OSError:
                        pass

            if checksum:
                actual_sum = file_checksum(part_out, checksum_type)
                if actual_sum.lower() != checksum.lower():
                    qpath = quarantine_file(part_out, dest, actual_hash=actual_sum)
                    shutil.rmtree(parts_dir, ignore_errors=True)
                    raise ChecksumMismatchError(
                        f"checksum mismatch ({checksum_type}): got {actual_sum}, expected {checksum}; quarantined at {qpath}",
                        quarantine_path=qpath,
                        checksum_type=checksum_type,
                        actual=actual_sum,
                        expected=checksum,
                    )

            replace_with_retry(part_out, dest)
            shutil.rmtree(parts_dir, ignore_errors=True)
            if progress:
                progress(total_written, total_written)
            return dest
        except _Canceled:
            raise DownloadError("canceled") from None
        finally:
            done_ev.set()
            wt.join(timeout=1)
