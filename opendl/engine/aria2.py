"""Optional aria2c backend via JSON-RPC (BitTorrent/Metalink/FTP/SFTP/advanced HTTP)."""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
import uuid

from ..core.net import is_loopback_url, urlopen_safe
from ..core.probe import probe
from .http import DownloadError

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
                 auth=None, limiter=None, aria2_args=None) -> str:
        if not shutil.which(self.binary):
            raise DownloadError("aria2c not found; install aria2 or use backend=http")
        dest = os.path.abspath(dest)
        out_dir = os.path.dirname(dest) or "."
        os.makedirs(out_dir, exist_ok=True)
        out_name = os.path.basename(dest)
        base_headers = dict(headers or {})

        # Pre-check HTTP(S) redirects against redirect_guard (SSRF protection).
        if redirect_guard is not None and url.lower().startswith(("http://", "https://")):
            info = probe(url, headers=base_headers, timeout=min(timeout, 15),
                         redirect_guard=redirect_guard, auth=auth)
            if info.blocked_redirect:
                raise DownloadError(f"blocked redirect: {info.blocked_redirect}")
            if info.final_url:
                url = info.final_url

        if auth is not None and hasattr(auth, "headers_for"):
            headers = auth.headers_for(url, base_headers)
        else:
            headers = base_headers

        is_magnet = url.lower().startswith("magnet:")
        is_torrent = is_magnet or url.lower().split("?", 1)[0].endswith(".torrent") or os.path.isfile(url)
        port = _free_port()
        secret = uuid.uuid4().hex
        args = [
            self.binary, "--enable-rpc=true", f"--rpc-listen-port={port}",
            f"--rpc-secret={secret}", "--rpc-listen-all=false", "--rpc-allow-origin-all=false",
            "--console-log-level=warn", f"--max-connection-per-server={connections}",
            f"--split={connections}", f"--max-tries={retries}", f"--dir={out_dir}",
            "--file-allocation=none", "--continue=true",
            "--no-proxy=127.0.0.1,localhost,::1",
        ]
        if is_loopback_url(url):
            args.append("--all-proxy=")
        elif auth is not None and hasattr(auth, "proxy_for"):
            px = auth.proxy_for(url)
            if px:
                args.append(f"--all-proxy={px}")

        if speed_limit:
            args.append(f"--max-download-limit={int(speed_limit)}")
        if checksum and not is_torrent:
            algo = _ARIA2_HASH.get((checksum_type or "sha256").lower(), checksum_type)
            args.append(f"--checksum={algo}={checksum}")
        if is_torrent:
            # Always default seed-time=0 so BitTorrent downloads don't hang forever;
            # user `--aria2-arg` entries are appended after and can override.
            from ..extras.integrations import aria2_torrent_args
            args.extend(aria2_torrent_args(seed_time=0))
            if aria2_args:
                args.extend(str(a) for a in aria2_args)

        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        gid = None
        try:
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
            if not ready:
                raise DownloadError("aria2 RPC did not start")

            opts = {} if is_torrent else {"out": out_name}
            if headers:
                opts["header"] = [f"{k}: {v}" for k, v in headers.items()]
            if is_torrent:
                local_torrent = url if os.path.isfile(url) else None
                if local_torrent:
                    with open(local_torrent, "rb") as f:
                        b64 = base64.b64encode(f.read()).decode()
                    gid = self._rpc(port, secret, "aria2.addTorrent", [b64, [], opts])
                else:
                    gid = self._rpc(port, secret, "aria2.addUri", [[url], opts])
            else:
                gid = self._rpc(port, secret, "aria2.addUri", [[url], opts])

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
                status = st.get("status")
                if status == "complete":
                    break
                if status == "error":
                    raise DownloadError(f"aria2 errorCode={st.get('errorCode')} {st.get('errorMessage','')}")
                if status == "removed":
                    raise DownloadError("removed")
                time.sleep(0.3)

            paths = [f.get("path") for f in (last_st.get("files") or []) if f.get("path")]
            for p in paths:
                if os.path.isfile(p):
                    return p
            if paths:
                common = os.path.commonpath(paths) if len(paths) > 1 else os.path.dirname(paths[0])
                if os.path.isdir(common):
                    return common
            if os.path.exists(dest):
                return dest
            cand = os.path.join(out_dir, out_name)
            if os.path.exists(cand):
                return cand
            return dest
        finally:
            try:
                if gid:
                    self._rpc(port, secret, "aria2.remove", [gid])
            except Exception:
                pass
            try:
                self._rpc(port, secret, "aria2.shutdown", [])
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
