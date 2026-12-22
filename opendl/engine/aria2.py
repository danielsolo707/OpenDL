"""Optional aria2c backend via JSON-RPC (BitTorrent/Metalink/FTP/advanced HTTP)."""
from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
import urllib.request

from urllib.parse import urlparse

from ..core.errors import DownloadError
from ..core.fsutil import remove_file_quiet, write_secret_temp_file
from ..core.net import is_loopback_url, resolve_proxy_for, urlopen_safe
from ..core.probe import _origin_of, _strip_sensitive_headers, probe
from ..core.transfer import make_transfer_snapshot

_ARIA2_HASH = {"sha256": "sha-256", "sha1": "sha-1", "sha512": "sha-512", "md5": "md5"}


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Aria2Engine:
    name = "aria2"

    def __init__(self, binary: str = "aria2c"):
        self.binary = shutil.which(binary) or binary

    def _rpc(self, port: int, secret: str, method: str, params: list):
        payload = {"jsonrpc": "2.0", "id": "opendl", "method": method,
                   "params": ([f"token:{secret}"] + params) if secret else params}
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/jsonrpc",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen_safe(req, timeout=15) as resp:
            out = json.loads(resp.read().decode())
        if "error" in out:
            raise DownloadError(f"aria2 rpc error: {out['error']}")
        return out.get("result")

    def download(self, url, dest, *, connections=4, speed_limit=0, retries=3, headers=None,
                 progress=None, stop_event=None, pause_event=None, checksum_type="sha256",
                 checksum=None, timeout=30, redirect_guard=None, domain_limiter=None,
                 auth=None, limiter=None, aria2_args=None,
                 proxy_mode="system", proxy_url=None,
                 on_telemetry=None, on_speed_hook=None) -> str:
        if not shutil.which(self.binary):
            raise DownloadError("aria2c not found; install aria2 or use backend=http")
        dest = os.path.abspath(dest)
        out_dir = os.path.dirname(dest) or "."
        os.makedirs(out_dir, exist_ok=True)
        out_name = os.path.basename(dest)
        base_headers = dict(headers or {})
        initial_url = url

        # Pre-check HTTP(S) redirects against redirect_guard (SSRF protection).
        if redirect_guard is not None and url.lower().startswith(("http://", "https://")):
            info = probe(url, headers=base_headers, timeout=min(timeout, 15),
                         redirect_guard=redirect_guard, auth=auth,
                         proxy_mode=proxy_mode, proxy_url=proxy_url)
            if info.blocked_redirect:
                raise DownloadError(f"blocked redirect: {info.blocked_redirect}")
            if info.final_url:
                url = info.final_url

        eff_base = _strip_sensitive_headers(base_headers) if _origin_of(url) != _origin_of(initial_url) else base_headers
        if auth is not None and hasattr(auth, "headers_for"):
            headers = auth.headers_for(url, eff_base)
        else:
            headers = eff_base

        is_magnet = url.lower().startswith("magnet:")
        is_local_torrent = os.path.isfile(url) and url.lower().endswith(".torrent")
        is_torrent = is_magnet or url.lower().split("?", 1)[0].endswith(".torrent") or is_local_torrent
        port = _free_port()
        secret = secrets.token_hex(16)
        conf_lines = [f"rpc-secret={secret}"]
        args = [
            self.binary, "--enable-rpc=true", f"--rpc-listen-port={port}",
            "--rpc-listen-all=false", "--rpc-allow-origin-all=false",
            "--console-log-level=warn", f"--max-connection-per-server={connections}",
            f"--split={connections}", f"--max-tries={max(1, 1 + max(0, int(retries)))}", f"--dir={out_dir}",
            "--file-allocation=none", "--continue=true",
            "--no-proxy=127.0.0.1,localhost,::1",
        ]
        socks_proxy_warn = None
        if is_loopback_url(url):
            args.append("--all-proxy=")
        else:
            explicit_px = auth.proxy_for(url) if (auth is not None and hasattr(auth, "proxy_for")) else None
            px = resolve_proxy_for(url, explicit_proxy=explicit_px, proxy_mode=proxy_mode, proxy_url=proxy_url)
            # aria2c only supports HTTP/HTTPS proxies in --all-proxy (not socks4/socks5).
            if px and urlparse(px).scheme.lower() in ("http", "https"):
                if "\r" in px or "\n" in px:
                    raise DownloadError("invalid proxy URL containing newline")
                conf_lines.append(f"all-proxy={px}")
            elif px and urlparse(px).scheme.lower().startswith("socks"):
                socks_proxy_warn = "aria2c does not support SOCKS proxies — running direct (use native http backend for SOCKS5)"
            elif (proxy_mode or "system").lower() == "direct":
                args.append("--all-proxy=")

        if speed_limit:
            args.append(f"--max-download-limit={int(speed_limit)}")
        # Checksum verification and quarantine are handled consistently in core/manager.py
        # after download completion so mismatched files are quarantined instead of left corrupt or deleted.
        if is_torrent:
            # Always default seed-time=0 so BitTorrent downloads don't hang forever;
            # user `--aria2-arg` entries are appended after and can override.
            from ..extras.integrations import aria2_torrent_args
            args.extend(aria2_torrent_args(seed_time=0))
            if aria2_args:
                args.extend(str(a) for a in aria2_args)

        conf_path = write_secret_temp_file("\n".join(conf_lines) + "\n", prefix="opendl-aria2-", suffix=".conf")
        args.append(f"--conf-path={conf_path}")

        proc = None
        gid = None
        try:
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ready = False
            for _ in range(50):
                if proc.poll() is not None:
                    raise DownloadError(f"aria2c exited early with code {proc.returncode}")
                try:
                    self._rpc(port, secret, "aria2.getVersion", [])
                    ready = True
                    break
                except Exception:
                    time.sleep(0.1)
            # Remove secret config file immediately once aria2c has parsed it.
            remove_file_quiet(conf_path)
            if not ready:
                raise DownloadError("aria2 RPC did not start")

            opts = {} if is_torrent else {"out": out_name}
            if headers:
                opts["header"] = [f"{k}: {v}" for k, v in headers.items()]
            if is_torrent:
                if is_local_torrent:
                    with open(url, "rb") as f:
                        b64 = base64.b64encode(f.read()).decode()
                    gid = self._rpc(port, secret, "aria2.addTorrent", [b64, [], opts])
                else:
                    gid = self._rpc(port, secret, "aria2.addUri", [[url], opts])
            else:
                gid = self._rpc(port, secret, "aria2.addUri", [[url], opts])

            if on_speed_hook is not None and gid:
                def _apply_live_rate(new_rate: int, _port=port, _sec=secret, _gid=gid) -> None:
                    try:
                        self._rpc(_port, _sec, "aria2.changeOption", [_gid, {"max-download-limit": str(max(0, int(new_rate)))}])
                    except Exception:
                        pass
                try:
                    on_speed_hook(_apply_live_rate)
                except Exception:
                    pass

            last_st = {}
            while True:
                if stop_event is not None and stop_event.is_set():
                    try:
                        self._rpc(port, secret, "aria2.remove", [gid])
                    except Exception:
                        pass
                    raise DownloadError("canceled")
                if pause_event is not None and pause_event.is_set():
                    try:
                        self._rpc(port, secret, "aria2.pause", [gid])
                    except Exception:
                        pass
                    while pause_event.is_set():
                        time.sleep(0.1)
                        if stop_event is not None and stop_event.is_set():
                            raise DownloadError("canceled")
                    try:
                        self._rpc(port, secret, "aria2.unpause", [gid])
                    except Exception:
                        pass
                st = self._rpc(port, secret, "aria2.tellStatus", [gid])
                last_st = st
                total = int(st.get("totalLength", "0") or 0)
                done = int(st.get("completedLength", "0") or 0)
                if progress:
                    progress(done, total)
                if on_telemetry is not None:
                    try:
                        act_conns = int(st.get("connections", "0") or 0)
                        dl_spd = float(st.get("downloadSpeed", "0") or 0.0)
                        bf = st.get("bitfield") or None
                        n_pieces = int(st.get("numPieces", "0") or 0)
                        seeders = int(st.get("numSeeders", "0") or 0)
                        note_parts = []
                        if is_torrent and seeders:
                            note_parts.append(f"{seeders} seeders")
                        if socks_proxy_warn:
                            note_parts.append(socks_proxy_warn)
                        on_telemetry(make_transfer_snapshot(
                            mode="torrent" if is_torrent else ("multi" if connections > 1 else "single"),
                            total=total,
                            downloaded=done,
                            allocated_bytes=done,
                            max_connections=max(connections, act_conns, 1),
                            active_connections=act_conns,
                            supports_ranges=True,
                            spans=[[0, done, max(0, total - 1), "downloading"]] if (not bf and total > 0) else [],
                            connections=[{
                                "id": 1,
                                "state": "downloading" if st.get("status") == "active" else str(st.get("status") or "idle"),
                                "start": 0,
                                "end": max(0, total - 1) if total > 0 else -1,
                                "downloaded": done,
                                "total": total,
                                "speed": round(dl_spd, 1),
                                "host": "BitTorrent Swarm" if is_torrent else (urlparse(url).hostname or "aria2"),
                                "retries": 0,
                                "note": f"{act_conns} peer/server conns" + (f" · {seeders} seeders" if seeders else ""),
                            }],
                            bitfield=bf,
                            bitfield_pieces=n_pieces,
                            state_note=" · ".join(note_parts) if note_parts else None,
                        ))
                    except Exception:
                        pass
                status = st.get("status")
                if status == "complete":
                    break
                if status == "error":
                    raise DownloadError(f"aria2 errorCode={st.get('errorCode')} {st.get('errorMessage','')}")
                if status == "removed":
                    raise DownloadError("removed")
                time.sleep(0.3)

            paths = [f.get("path") for f in (last_st.get("files") or []) if f.get("path")]
            existing_files = [p for p in paths if os.path.isfile(p)]
            if len(existing_files) > 1:
                try:
                    common = os.path.commonpath(existing_files)
                    if os.path.isdir(common):
                        return common
                except ValueError:
                    pass
            if len(existing_files) == 1:
                return existing_files[0]
            if paths:
                try:
                    common = os.path.commonpath(paths) if len(paths) > 1 else os.path.dirname(paths[0])
                    if os.path.isdir(common):
                        return common
                except ValueError:
                    pass
            if os.path.exists(dest):
                return dest
            cand = os.path.join(out_dir, out_name)
            if os.path.exists(cand):
                return cand
            return dest
        finally:
            if on_speed_hook is not None:
                try:
                    on_speed_hook(None)
                except Exception:
                    pass
            remove_file_quiet(conf_path)
            try:
                if gid:
                    self._rpc(port, secret, "aria2.remove", [gid])
            except Exception:
                pass
            try:
                self._rpc(port, secret, "aria2.shutdown", [])
            except Exception:
                pass
            if proc is not None:
                try:
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=5)
                    except Exception:
                        pass
