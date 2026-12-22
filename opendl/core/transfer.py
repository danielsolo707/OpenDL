"""Unified live transfer telemetry and FDM-style 2D block map computation (zero deps)."""
from __future__ import annotations

import json
import os
import time
from typing import Any, Optional, Sequence

BLOCK_PENDING = 0
BLOCK_PREALLOC = 1
BLOCK_PARTIAL = 2
BLOCK_ACTIVE = 3
BLOCK_DONE = 4
BLOCK_RETRYING = 5

_STREAM_BLOCK_UNITS = (
    64 * 1024,
    128 * 1024,
    256 * 1024,
    512 * 1024,
    1024 * 1024,
    2 * 1024 * 1024,
    4 * 1024 * 1024,
    8 * 1024 * 1024,
    16 * 1024 * 1024,
    32 * 1024 * 1024,
    64 * 1024 * 1024,
    128 * 1024 * 1024,
)


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    out: list[tuple[int, int]] = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = out[-1]
        if s <= pe + 1:
            if e > pe:
                out[-1] = (ps, e)
        else:
            out.append((s, e))
    return out


def _decode_bitfield_bits(bitfield_hex: str, total_pieces: int = 0) -> list[int]:
    raw = (bitfield_hex or "").strip()
    if not raw:
        return []
    if len(raw) % 2 == 1:
        raw += "0"
    try:
        data = bytes.fromhex(raw)
    except ValueError:
        return []
    bits: list[int] = []
    for byte in data:
        for shift in range(7, -1, -1):
            bits.append((byte >> shift) & 1)
    if total_pieces > 0 and len(bits) > total_pieces:
        bits = bits[:total_pieces]
    return bits


def compute_block_map(
    spans: Sequence[Sequence[Any]],
    total: int,
    num_blocks: int,
    *,
    downloaded: int = 0,
    allocated_bytes: int = 0,
    mode: str = "multi",
    bitfield_hex: Optional[str] = None,
    bitfield_pieces: int = 0,
    active_offsets: Optional[Sequence[int]] = None,
    retrying_offsets: Optional[Sequence[int]] = None,
    completed: bool = False,
) -> dict[str, Any]:
    """Map transfer spans (or torrent bitfield / unknown-size stream) onto `num_blocks` cells.

    Returns a JSON-friendly dictionary with:
    - `blocks`: list[int] of BLOCK_* states (0..5)
    - `fills`: list[float] in [0.0, 1.0] for smooth partial-block rendering
    - `block_size`: approximate bytes represented by each cell
    - `done_blocks`: count of fully completed cells
    - `total_blocks`: len(blocks)
    - `streaming`: bool (True when total size is unknown)
    """
    n = max(1, min(4096, int(num_blocks or 1)))
    tot = max(0, int(total or 0))
    dl = max(0, int(downloaded or 0))
    alloc = max(0, int(allocated_bytes or 0))

    if completed:
        bsize = max(1, (tot or dl) // n) if (tot or dl) > 0 else 0
        return {
            "blocks": [BLOCK_DONE] * n,
            "fills": [1.0] * n,
            "block_size": bsize,
            "done_blocks": n,
            "total_blocks": n,
            "streaming": False,
        }

    # 1) BitTorrent real piece bitfield (e.g. from aria2 tellStatus)
    if bitfield_hex:
        bits = _decode_bitfield_bits(bitfield_hex, total_pieces=bitfield_pieces)
        if bits:
            pcount = len(bits)
            blocks: list[int] = []
            fills: list[float] = []
            done_cnt = 0
            for i in range(n):
                p0 = (i * pcount) // n
                p1 = max(p0 + 1, ((i + 1) * pcount) // n)
                p1 = min(pcount, p1)
                span_bits = bits[p0:p1]
                ones = sum(span_bits)
                ratio = ones / max(1, len(span_bits))
                fills.append(round(ratio, 3))
                if ones >= len(span_bits):
                    blocks.append(BLOCK_DONE)
                    done_cnt += 1
                elif ones > 0:
                    blocks.append(BLOCK_PARTIAL)
                else:
                    blocks.append(BLOCK_PENDING)
            bsize = max(1, tot // n) if tot > 0 else 0
            return {
                "blocks": blocks,
                "fills": fills,
                "block_size": bsize,
                "done_blocks": done_cnt,
                "total_blocks": n,
                "streaming": False,
            }

    # 2) Unknown-size streaming mode (e.g. chunked GitHub branch zip without Content-Length)
    if tot <= 0:
        unit = _STREAM_BLOCK_UNITS[0]
        target_cap = max(1, int(n * 0.80))
        for cand in _STREAM_BLOCK_UNITS:
            unit = cand
            if dl <= cand * target_cap:
                break
        while dl > unit * target_cap:
            unit *= 2
        full_blocks = min(n - 1, dl // unit) if dl > 0 else 0
        rem = (dl - full_blocks * unit) if dl > 0 else 0
        rem_ratio = min(1.0, rem / float(unit)) if unit > 0 else 0.0
        blocks = [BLOCK_PENDING] * n
        fills = [0.0] * n
        for i in range(full_blocks):
            blocks[i] = BLOCK_DONE
            fills[i] = 1.0
        is_live = mode in ("stream_unknown", "single", "multi", "hls")
        if full_blocks < n and (dl > 0 or is_live):
            blocks[full_blocks] = BLOCK_ACTIVE if is_live else (BLOCK_PARTIAL if rem > 0 else BLOCK_PENDING)
            fills[full_blocks] = round(max(0.15 if is_live else 0.0, rem_ratio), 3)
        return {
            "blocks": blocks,
            "fills": fills,
            "block_size": unit,
            "done_blocks": full_blocks,
            "total_blocks": n,
            "streaming": True,
        }

    # 3) Known-size byte-accurate span projection (O(len(spans) + n))
    raw_intervals: list[tuple[int, int]] = []
    act_pts: list[int] = list(int(x) for x in (active_offsets or ()) if isinstance(x, (int, float)) and x >= 0)
    ret_pts: list[int] = list(int(x) for x in (retrying_offsets or ()) if isinstance(x, (int, float)) and x >= 0)

    for sp in spans or ():
        if not isinstance(sp, (list, tuple)) or len(sp) < 3:
            continue
        try:
            s = max(0, int(sp[0]))
            d = max(0, int(sp[1]))
            e = int(sp[2])
        except (TypeError, ValueError):
            continue
        if e < 0:
            e = max(s, tot - 1)
        e = min(e, tot - 1)
        if s >= tot:
            continue
        want = max(0, e - s + 1)
        d = min(d, want)
        if d > 0:
            raw_intervals.append((s, s + d - 1))
        if len(sp) >= 4:
            st = str(sp[3] or "").lower()
            cur = min(tot - 1, s + d)
            if st in ("downloading", "active", "connecting", "stealing") and d < want:
                act_pts.append(cur)
            elif st == "retrying" and d < want:
                ret_pts.append(cur)

    if not raw_intervals and dl > 0:
        capped = min(dl, tot)
        if capped > 0:
            raw_intervals.append((0, capped - 1))

    merged = _merge_intervals(raw_intervals)

    act_blocks: set[int] = set()
    ret_blocks: set[int] = set()
    for pt in act_pts:
        if 0 <= pt < tot:
            act_blocks.add(min(n - 1, (pt * n) // tot))
    for pt in ret_pts:
        if 0 <= pt < tot:
            ret_blocks.add(min(n - 1, (pt * n) // tot))

    blocks = [BLOCK_PENDING] * n
    fills = [0.0] * n
    done_cnt = 0
    m_idx = 0
    m_len = len(merged)

    for i in range(n):
        b_start = (i * tot) // n
        b_end = ((i + 1) * tot) // n - 1
        if b_end < b_start:
            b_end = b_start
        if b_end >= tot:
            b_end = tot - 1
        b_len = b_end - b_start + 1

        while m_idx < m_len and merged[m_idx][1] < b_start:
            m_idx += 1

        covered = 0
        j = m_idx
        while j < m_len and merged[j][0] <= b_end:
            ov_s = max(b_start, merged[j][0])
            ov_e = min(b_end, merged[j][1])
            if ov_e >= ov_s:
                covered += ov_e - ov_s + 1
            if merged[j][1] <= b_end:
                j += 1
            else:
                break

        ratio = min(1.0, covered / float(max(1, b_len)))
        fills[i] = round(ratio, 3)

        if covered >= b_len:
            blocks[i] = BLOCK_DONE
            done_cnt += 1
        elif i in ret_blocks:
            blocks[i] = BLOCK_RETRYING
        elif i in act_blocks:
            blocks[i] = BLOCK_ACTIVE
        elif covered > 0:
            blocks[i] = BLOCK_PARTIAL
        elif 0 < alloc < tot and b_start < alloc:
            blocks[i] = BLOCK_PREALLOC
        else:
            blocks[i] = BLOCK_PENDING

    return {
        "blocks": blocks,
        "fills": fills,
        "block_size": max(1, tot // n),
        "done_blocks": done_cnt,
        "total_blocks": n,
        "streaming": False,
    }


def make_transfer_snapshot(
    *,
    mode: str,
    total: int,
    downloaded: int,
    max_connections: int,
    active_connections: int = 0,
    supports_ranges: Optional[bool] = None,
    single_reason: Optional[str] = None,
    allocated_bytes: int = 0,
    spans: Optional[list[list[Any]]] = None,
    connections: Optional[list[dict[str, Any]]] = None,
    bitfield: Optional[str] = None,
    bitfield_pieces: int = 0,
    state_note: Optional[str] = None,
    waiting_network: bool = False,
) -> dict[str, Any]:
    """Build a normalized, JSON-serializable live transfer telemetry payload."""
    tot = max(0, int(total or 0))
    dl = max(0, int(downloaded or 0))
    alloc = max(0, int(allocated_bytes or 0))
    return {
        "mode": mode,
        "total": tot,
        "downloaded": dl,
        "allocated_bytes": alloc,
        "prealloc_pct": round(min(100.0, alloc * 100.0 / tot), 1) if (tot > 0 and alloc > 0) else (100.0 if tot > 0 and dl >= tot else 0.0),
        "supports_ranges": supports_ranges,
        "single_reason": single_reason,
        "active_connections": max(0, int(active_connections)),
        "max_connections": max(1, int(max_connections or 1)),
        "spans": spans if spans is not None else [],
        "connections": connections if connections is not None else [],
        "bitfield": bitfield,
        "bitfield_pieces": max(0, int(bitfield_pieces or 0)),
        "state_note": state_note,
        "waiting_network": bool(waiting_network),
        "updated_at": round(time.time(), 3),
    }


def telemetry_from_disk(
    dest: Optional[str],
    *,
    total: int = 0,
    downloaded: int = 0,
    status: str = "paused",
    max_connections: int = 4,
    supports_ranges: Optional[bool] = None,
    protocol: str = "http",
    backend: str = "auto",
) -> dict[str, Any]:
    """Reconstruct a consistent TransferSnapshot from `.opendl`/`.part` or job fields when idle."""
    tot = max(0, int(total or 0))
    dl = max(0, int(downloaded or 0))
    st = str(status or "").lower()

    if st == "completed":
        eff_tot = tot or dl
        spans_done = [[0, eff_tot, max(0, eff_tot - 1), "done"]] if eff_tot > 0 else []
        return make_transfer_snapshot(
            mode="multi" if max_connections > 1 else "single",
            total=eff_tot,
            downloaded=eff_tot,
            allocated_bytes=eff_tot,
            max_connections=max_connections,
            active_connections=0,
            supports_ranges=supports_ranges,
            spans=spans_done,
            connections=[],
        )

    meta: Optional[dict[str, Any]] = None
    part_size = 0
    if dest:
        meta_path = dest + ".opendl"
        part_path = dest + ".part"
        try:
            if os.path.isfile(meta_path):
                with open(meta_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    meta = raw
        except (OSError, ValueError):
            meta = None
        try:
            if os.path.isfile(part_path):
                part_size = os.path.getsize(part_path)
        except OSError:
            part_size = 0

    spans: list[list[Any]] = []
    mode = "single"
    single_reason: Optional[str] = None
    if meta is not None:
        m_tot = int(meta.get("total") or 0)
        if m_tot > 0 and tot <= 0:
            tot = m_tot
        if meta.get("supports_ranges") is not None and supports_ranges is None:
            supports_ranges = bool(meta.get("supports_ranges"))
        if meta.get("mode"):
            mode = str(meta.get("mode"))
        if meta.get("single_reason"):
            single_reason = str(meta.get("single_reason"))
        raw_spans = meta.get("spans")
        if isinstance(raw_spans, list):
            for sp in raw_spans:
                if isinstance(sp, (list, tuple)) and len(sp) >= 3:
                    s, d, e = int(sp[0]), int(sp[1]), int(sp[2])
                    want = (e - s + 1) if e >= s else 0
                    sp_state = "done" if (want > 0 and d >= want) else "paused"
                    spans.append([s, d, e, sp_state])
            if len(spans) > 1:
                mode = "multi"
        if not spans and dest and isinstance(meta.get("segments"), list):
            parts_dir = dest + ".opendl-parts"
            if os.path.isdir(parts_dir):
                for seg_i, bounds in enumerate(meta["segments"]):
                    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
                        continue
                    s, e = int(bounds[0]), int(bounds[1])
                    want = max(0, e - s + 1)
                    segfile = os.path.join(parts_dir, f"seg_{seg_i:06d}")
                    have = os.path.getsize(segfile) if os.path.isfile(segfile) else 0
                    sp_state = "done" if (want > 0 and have >= want) else "paused"
                    spans.append([s, have, e, sp_state])
                if len(spans) > 1:
                    mode = "multi"

    if not spans and dl > 0:
        if tot > 0:
            spans = [[0, min(dl, tot), tot - 1, "done" if dl >= tot else "paused"]]
        else:
            spans = [[0, dl, -1, "paused"]]
            mode = "stream_unknown"
            if not single_reason:
                single_reason = "Server did not report Content-Length (streaming download)"

    if protocol == "bittorrent" or backend in ("aria2", "qbittorrent") and protocol == "bittorrent":
        mode = "torrent"
    elif tot <= 0 and dl > 0:
        mode = "stream_unknown"

    return make_transfer_snapshot(
        mode=mode,
        total=tot,
        downloaded=max(dl, sum(int(sp[1]) for sp in spans) if spans else 0),
        allocated_bytes=part_size,
        max_connections=max_connections,
        active_connections=0,
        supports_ranges=supports_ranges,
        single_reason=single_reason,
        spans=spans,
        connections=[],
    )
