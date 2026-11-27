"""Optional aria2c backend via JSON-RPC (BitTorrent/Metalink/FTP/SFTP/advanced HTTP)."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
import uuid

from .http import DownloadError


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
        req = urllib.request.Request(f"http://127.0.0.1:{port}/jsonrpc",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            out = json.loads(resp.read().decode())
        if "error" in out:
            raise DownloadError(f"aria2 rpc error: {out['error']}")
        return out.get("result")

    def download(self, url, dest, *, connections=4, speed_limit=0, retries=3, headers=None,
                 progress=None, stop_event=None, pause_event=None, checksum_type="sha256",
                 checksum=None, timeout=30) -> str:
        if not shutil.which(self.binary):
            raise DownloadError("aria2c not found; install aria2 or use backend=http")
        dest = os.path.abspath(dest)
        out_dir = os.path.dirname(dest) or "."
        os.makedirs(out_dir, exist_ok=True)
        out_name = os.path.basename(dest)
        port = _free_port()
        secret = uuid.uuid4().hex
        args = [self.binary, "--enable-rpc=true", f"--rpc-listen-port={port}",
                f"--rpc-secret={secret}", "--rpc-listen-all=false", "--rpc-allow-origin-all=false",
                "--console-log-level=warn", f"--max-connection-per-server={connections}",
                f"--split={connections}", f"--max-tries={retries}", f"--dir={out_dir}",
                "--file-allocation=none", "--continue=true"]
        if speed_limit:
            args.append(f"--max-download-limit={int(speed_limit)}")
        if checksum:
            args.append(f"--checksum={checksum_type}={checksum}")
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        gid = None
        try:
            # wait for RPC
            for _ in range(50):
                try:
                    self._rpc(port, secret, "aria2.getVersion", [])
                    break
                except Exception:
                    time.sleep(0.1)
            opts = {"out": out_name}
            if url.lower().endswith(".torrent") or url.startswith("magnet:"):
                pass
            gid = self._rpc(port, secret, "aria2.addUri", [[url], opts])
            total = 0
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
            # aria2 may name output differently for torrents; find result
            if not os.path.exists(dest):
                # search out_dir for newest matching
                if os.path.isdir(out_dir):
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
                proc.kill()
