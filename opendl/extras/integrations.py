"""Per-domain rate/auth/proxy/TLS, bandwidth scheduling + quota, BitTorrent args,
GPG/cosign, ffmpeg/yt-dlp post-processing, service install, connect SSH tunnel."""
from __future__ import annotations

import base64
import os
import shlex
import shutil
import subprocess
import time
from typing import Optional
from urllib.parse import urlparse, urlsplit

from . import DomainRateLimiter
from ..core.net import in_time_window


def domain_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


class PerDomainLimiter(DomainRateLimiter):
    """Backward-compatible alias sharing `DomainRateLimiter` implementation."""

    def __init__(self, default: int = 0, per_domain: Optional[dict] = None):
        super().__init__(default=default, per_domain=per_domain)
        self.per_domain = self.rates
        self._limiters = self.limiters

    def set_domain(self, domain: str, rate: int):
        self.set(domain, rate)


class DomainAuth:
    """Per-domain auth + proxy + TLS. Produces per-request headers + opener hints."""

    def __init__(self):
        self.headers: dict = {}
        self.cookies: dict = {}
        self.basic: dict = {}
        self.netrc: bool = True
        self.proxy: dict = {}
        self.no_proxy: list = []
        self.client_tls: dict = {}
        self.insecure_tls_domains: set = set()

    def add_header(self, domain: str, header: str, value: str):
        self.headers.setdefault(domain.lower(), {})[header] = value

    def add_cookie(self, domain: str, cookie: str):
        self.cookies[domain.lower()] = cookie

    def add_basic(self, domain: str, username: str, password: str):
        self.basic[domain.lower()] = (username, password)

    def headers_for(self, url: str, base: Optional[dict] = None) -> dict:
        d = domain_of(url)
        scheme = urlparse(url).scheme.lower()
        h = dict(base or {})
        h.update(self.headers.get(d, {}))
        if d in self.cookies:
            h["Cookie"] = self.cookies[d]
        if d in self.basic:
            u, p = self.basic[d]
            h["Authorization"] = "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()
        # Only use ~/.netrc credentials over HTTPS to prevent cleartext credential leaks.
        if self.netrc and scheme == "https" and not any(k.lower() == "authorization" for k in h):
            try:
                import netrc
                auth = netrc.netrc().authenticators(d)
                if auth:
                    u, _, p = auth
                    h["Authorization"] = "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()
            except Exception:
                pass
        return h

    def proxy_for(self, url: str) -> Optional[str]:
        d = domain_of(url)
        if any(d == np or d.endswith("." + np) for np in self.no_proxy):
            return None
        scheme = urlparse(url).scheme.lower()
        return self.proxy.get(d) or self.proxy.get(scheme) or self.proxy.get("*")

    def proxy_env(self) -> dict:
        env = {}
        for scheme, proxy in self.proxy.items():
            s = (scheme or "").strip().lower()
            if s not in ("http", "https", "all"):
                continue
            env[f"{s.upper()}_PROXY"] = proxy
            env[f"{s}_proxy"] = proxy
        if self.no_proxy:
            env["NO_PROXY"] = ",".join(self.no_proxy)
            env["no_proxy"] = ",".join(self.no_proxy)
        return env

    def tls_verify_for(self, url: str) -> bool:
        return domain_of(url) not in self.insecure_tls_domains


class BandwidthScheduler:
    """Scheduled bandwidth: `window` (start/stop HH:MM) -> limit inside window, `outside` limit outside."""

    def __init__(self, inside_limit: int = 0, outside_limit: int = 0,
                 start_hm: Optional[str] = None, stop_hm: Optional[str] = None):
        self.inside_limit = max(0, int(inside_limit))
        self.outside_limit = max(0, int(outside_limit))
        self.start_hm = start_hm
        self.stop_hm = stop_hm

    def current_limit(self, now=None) -> int:
        return self.inside_limit if in_time_window(self.start_hm, self.stop_hm, now) else self.outside_limit


class Quota:
    """Total byte quota. `allow(n)` -> bool; `add(n)` records."""

    def __init__(self, total_bytes: int = 0, period_seconds: int = 0):
        import threading
        self.total = max(0, int(total_bytes))
        self.period = max(0, int(period_seconds))
        self.used = 0
        self.window_start = time.time()
        self._lock = threading.Lock()

    def _maybe_reset(self):
        if self.period and time.time() - self.window_start >= self.period:
            self.used = 0
            self.window_start = time.time()

    def remaining(self) -> int:
        with self._lock:
            self._maybe_reset()
            return self.total - self.used if self.total else 1 << 62

    def allow(self, n: int) -> bool:
        with self._lock:
            self._maybe_reset()
            return self.total == 0 or self.used + n <= self.total

    def add(self, n: int):
        with self._lock:
            self._maybe_reset()
            self.used += max(0, int(n))


def aria2_torrent_args(*, seed_time: Optional[int] = None, seed_ratio: Optional[float] = None,
                       max_seeds: Optional[int] = None, enable_dht: bool = True, enable_lpd: bool = False,
                       enable_pex: bool = True, tracker: Optional[list] = None, bt_tracker: Optional[str] = None,
                       web_seed: Optional[list] = None, bt_web_seed: Optional[str] = None,
                       max_upload_limit: int = 0, listen_port: int = 6881, dht_port: int = 6881) -> list:
    """Build aria2c args for BitTorrent passthrough + seeding."""
    args = [
        "--enable-dht=" + ("true" if enable_dht else "false"),
        "--bt-enable-lpd=" + ("true" if enable_lpd else "false"),
        "--enable-peer-exchange=" + ("true" if enable_pex else "false"),
        f"--listen-port={int(listen_port)}",
        f"--dht-listen-port={int(dht_port)}",
    ]
    if seed_time is not None:
        args.append(f"--seed-time={int(seed_time)}")
    if seed_ratio is not None:
        args.append(f"--seed-ratio={float(seed_ratio)}")
    if max_seeds is not None:
        args.append(f"--bt-max-peers={int(max_seeds)}")
    trackers = list(tracker or []) + ([bt_tracker] if bt_tracker else [])
    if trackers:
        args.append("--bt-tracker=" + ",".join(t for t in trackers if t))
    seeds = list(web_seed or []) + ([bt_web_seed] if bt_web_seed else [])
    for ws in seeds:
        if ws:
            args.append("--bt-web-seed=" + ws)
    if max_upload_limit:
        args.append(f"--max-upload-limit={int(max_upload_limit)}")
    return args


def gpg_available() -> bool:
    return shutil.which("gpg") is not None or shutil.which("gpg2") is not None


def cosign_available() -> bool:
    return shutil.which("cosign") is not None


def gpg_verify(file_path: str, signature_path: str, keyring: Optional[str] = None) -> bool:
    gpg = shutil.which("gpg") or shutil.which("gpg2")
    if not gpg or not os.path.exists(signature_path):
        return False
    args = [gpg, "--batch", "--yes"]
    if keyring:
        args += ["--no-default-keyring", "--keyring", keyring]
    args += ["--verify", signature_path, file_path]
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=60).returncode == 0
    except Exception:
        return False


def cosign_verify(file_path: str, signature_path: str, key: Optional[str] = None,
                  cert_identity: Optional[str] = None, oidc_issuer: Optional[str] = None) -> bool:
    cosign = shutil.which("cosign")
    if not cosign or not os.path.exists(signature_path):
        return False
    args = [cosign, "verify-blob"]
    if key:
        args += ["--key", key]
    elif cert_identity:
        args += ["--certificate-identity", cert_identity, "--certificate-oidc-issuer", oidc_issuer or ""]
    args += ["--signature", signature_path, file_path]
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=60).returncode == 0
    except Exception:
        return False


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def ffmpeg_convert(input_path: str, output_path: str, args: Optional[list] = None, timeout: int = 600) -> bool:
    ff = shutil.which("ffmpeg")
    if not ff or not os.path.exists(input_path):
        return False
    cmd = [ff, "-y", "-i", input_path, *(args or []), output_path]
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout).returncode == 0
    except Exception:
        return False


def ytdlp_postprocess(input_path: str, output_path: str, mode: str = "extract-audio", timeout: int = 600) -> bool:
    """Post-process an already-downloaded media file using ffmpeg."""
    if not shutil.which("ffmpeg"):
        return False
    if mode == "extract-audio":
        return ffmpeg_convert(input_path, output_path, ["-vn"], timeout=timeout)
    if mode == "remux":
        return ffmpeg_convert(input_path, output_path, ["-c", "copy"], timeout=timeout)
    return False


def write_service(name: str = "opendl", root: str = "Downloads", port: int = 8000, token_env: str = "OPENDL_MCP_TOKEN",
                  dest_dir: Optional[str] = None, token: str = "CHANGE_ME", dry_run: bool = True) -> dict:
    """Install a user service snippet. `dry_run=True` returns snippet; `dry_run=False` writes file (NOT auto-start)."""
    from ..core.fsutil import write_secret_file
    from ..core.manager import default_state_dir
    from . import service_plan
    for field_name, val in (("name", name), ("root", root), ("token_env", token_env), ("token", token)):
        if any(ch in str(val) for ch in ("\r", "\n", "\x00")):
            raise ValueError(f"invalid control character in {field_name}")
    plan = service_plan(name=name, root=root, port=port, token_env=token_env)
    result = {"dry_run": dry_run, **plan}
    if not dry_run:
        unit = plan["systemd_user_unit"].replace("CHANGE_ME", token)
        if os.name != "nt":
            target_dir = dest_dir or os.path.expanduser("~/.config/systemd/user")
            os.makedirs(target_dir, exist_ok=True)
            path = os.path.join(target_dir, f"{name}.service")
            write_secret_file(path, unit)
            result["written"] = path
            result["next"] = f"systemctl --user daemon-reload && systemctl --user enable --now {name}"
        else:
            target_dir = dest_dir or default_state_dir()
            os.makedirs(target_dir, exist_ok=True)
            run_path = os.path.join(target_dir, f"{name}-run.cmd")
            install_path = os.path.join(target_dir, f"{name}-install.cmd")
            run_lines = ["@echo off", "setlocal"]
            if token and token != "CHANGE_ME":
                run_lines.append(f'set "{token_env}={token}"')
            run_lines.append(f'opendl-mcp --http --port {int(port)} --root "{root}"')
            write_secret_file(run_path, "\r\n".join(run_lines) + "\r\n")
            task = f'schtasks /Create /SC ONLOGON /TN "{name}" /TR "\\"{run_path}\\"" /F'
            write_secret_file(install_path, "@echo off\r\n" + task + "\r\n")
            result["windows_scheduled_task"] = task
            result["written"] = run_path
            result["install_script"] = install_path
            result["next"] = f'run "{install_path}" once to register the logon task'
            result["note"] = "Windows: token is stored in owner-only launcher env (never on schtasks or opendl-mcp argv)"
    return result


def ssh_tunnel_command(local_port: int, remote_host: str, remote_port: int = 8000, ssh_user: Optional[str] = None,
                       ssh_port: int = 22, key: Optional[str] = None) -> str:
    """Build an SSH tunnel command (`ssh -L`). Not executed."""
    for lbl, val in (("remote_host", remote_host), ("ssh_user", ssh_user), ("key", key)):
        if val is not None and any(ch in str(val) for ch in ("\r", "\n", "\x00")):
            raise ValueError(f"invalid control character in {lbl}")
    if not remote_host or remote_host.strip().startswith("-"):
        raise ValueError(f"invalid ssh remote_host: {remote_host!r}")
    if ssh_user and ssh_user.strip().startswith("-"):
        raise ValueError(f"invalid ssh_user: {ssh_user!r}")
    user_at = f"{ssh_user}@" if ssh_user else ""
    if ":" in remote_host and not remote_host.startswith("["):
        remote_host = f"[{remote_host}]"
    parts = ["ssh", "-N", "-L", f"{local_port}:127.0.0.1:{remote_port}"]
    if ssh_port != 22:
        parts += ["-p", str(ssh_port)]
    if key:
        parts += ["-i", shlex.quote(key)]
    parts.append(f"{user_at}{remote_host}")
    return " ".join(parts)


def _split_host_port(host: str, default_port: int = 8000):
    raw = host if "://" in host else "//" + host
    try:
        p = urlsplit(raw)
        return p.hostname or host, p.port or default_port
    except ValueError:
        return host, default_port


def connect_remote(host: str, token: Optional[str] = None, local_port: Optional[int] = None,
                   ssh_user: Optional[str] = None, ssh_port: int = 22) -> dict:
    from . import connect_info
    if local_port:
        remote_host, remote_port = _split_host_port(host)
        tunnel = ssh_tunnel_command(local_port, remote_host, remote_port=remote_port,
                                    ssh_user=ssh_user, ssh_port=ssh_port)
        info = connect_info(f"127.0.0.1:{local_port}", token=token)
        info["tunnel_command"] = tunnel
        info["note"] = "run tunnel in background; local-only + token; never expose publicly; use TLS remote if not tunneled"
        return info
    return connect_info(host, token=token)
