"""P1-P8 additions: per-domain rate + auth + proxy/TLS, bandwidth scheduling + quota,
BitTorrent passthrough + seeding, GPG/cosign, ffmpeg/yt-dlp post, TUI search, web controls,
service install, connect SSH tunnel."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from typing import Optional
from urllib.parse import urlparse

from .ratelimit import RateLimiter

# ---------------- P1: per-domain rate + per-domain auth + proxy/TLS ----------------

def domain_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


class PerDomainLimiter:
    """Per-domain + global token-bucket rate limiting."""
    def __init__(self, default: int = 0, per_domain: Optional[dict] = None):
        self.default = max(0, int(default))
        self.per_domain = {k.lower(): max(0, int(v)) for k, v in (per_domain or {}).items()}
        self._limiters: dict = {}

    def set_domain(self, domain: str, rate: int):
        self.per_domain[domain.lower()] = max(0, int(rate))
        if domain.lower() in self._limiters:
            self._limiters[domain.lower()].set_rate(rate)

    def acquire(self, url: str, n: int):
        d = domain_of(url)
        lim = self._limiters.get(d)
        if lim is None:
            lim = RateLimiter(self.per_domain.get(d, self.default)); self._limiters[d] = lim
        lim.acquire(n)


class DomainAuth:
    """Per-domain auth + proxy + TLS. Produces per-request headers + opener hints."""
    def __init__(self):
        self.headers: dict = {}        # domain -> {header: value}
        self.cookies: dict = {}        # domain -> cookie string
        self.basic: dict = {}          # domain -> (user, pass)
        self.netrc: bool = True
        self.proxy: dict = {}          # scheme -> proxy url, or "domain"->proxy
        self.no_proxy: list = []
        self.client_tls: dict = {}     # domain -> {certfile,keyfile,cafile}
        self.insecure_tls_domains: set = set()  # explicit only

    def add_header(self, domain: str, header: str, value: str):
        self.headers.setdefault(domain.lower(), {})[header] = value

    def add_cookie(self, domain: str, cookie: str):
        self.cookies[domain.lower()] = cookie

    def add_basic(self, domain: str, username: str, password: str):
        self.basic[domain.lower()] = (username, password)

    def headers_for(self, url: str, base: Optional[dict] = None) -> dict:
        d = domain_of(url); h = dict(base or {})
        h.update(self.headers.get(d, {}))
        if d in self.cookies:
            h["Cookie"] = self.cookies[d]
        if d in self.basic:
            import base64
            u, p = self.basic[d]; h["Authorization"] = "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()
        # netrc fallback
        if self.netrc and "Authorization" not in h:
            try:
                import netrc
                auth = netrc.netrc().authenticators(d)
                if auth:
                    u, _, p = auth; h["Authorization"] = "Basic " + __import__("base64").b64encode(f"{u}:{p}".encode()).decode()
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
            env[f"{scheme.upper()}_PROXY"] = proxy; env[f"{scheme}_proxy"] = proxy
        if self.no_proxy:
            env["NO_PROXY"] = ",".join(self.no_proxy); env["no_proxy"] = ",".join(self.no_proxy)
        return env

    def tls_verify_for(self, url: str) -> bool:
        return domain_of(url) not in self.insecure_tls_domains  # secure default; insecure only explicit


# ---------------- P2: bandwidth scheduling + total quota ----------------

def in_time_window(start_hm: Optional[str], stop_hm: Optional[str], now=None) -> bool:
    if not start_hm or not stop_hm:
        return True
    now = now or time.localtime()
    cur = now.tm_hour * 60 + now.tm_min
    def hm(s):
        h, m = s.split(":"); return int(h) * 60 + int(m)
    a, b = hm(start_hm), hm(stop_hm)
    return a <= cur <= b if a <= b else (cur >= a or cur <= b)


class BandwidthScheduler:
    """Scheduled bandwidth: `window` (start/stop HH:MM) -> limit inside window, `outside` limit outside."""
    def __init__(self, inside_limit: int = 0, outside_limit: int = 0, start_hm: Optional[str] = None, stop_hm: Optional[str] = None):
        self.inside_limit = max(0, int(inside_limit)); self.outside_limit = max(0, int(outside_limit))
        self.start_hm = start_hm; self.stop_hm = stop_hm

    def current_limit(self, now=None) -> int:
        return self.inside_limit if in_time_window(self.start_hm, self.stop_hm, now) else self.outside_limit


class Quota:
    """Total byte quota. `allow(n)` -> bool; `add(n)` records."""
    def __init__(self, total_bytes: int = 0, period_seconds: int = 0):
        self.total = max(0, int(total_bytes)); self.period = max(0, int(period_seconds))
        self.used = 0; self.window_start = time.time()

    def _maybe_reset(self):
        if self.period and time.time() - self.window_start >= self.period:
            self.used = 0; self.window_start = time.time()

    def remaining(self) -> int:
        self._maybe_reset(); return self.total - self.used if self.total else 1 << 62

    def allow(self, n: int) -> bool:
        self._maybe_reset(); return self.total == 0 or self.used + n <= self.total

    def add(self, n: int):
        self._maybe_reset(); self.used += max(0, int(n))


# ---------------- P3: BitTorrent full passthrough + seeding (via aria2c) ----------------

def aria2_torrent_args(*, seed_time: Optional[int] = None, seed_ratio: Optional[float] = None,
                       max_seeds: Optional[int] = None, enable_dht: bool = True, enable_lpd: bool = False,
                       enable_pex: bool = True, tracker: Optional[list] = None, bt_tracker: Optional[str] = None,
                       web_seed: Optional[list] = None, bt_web_seed: Optional[str] = None,
                       max_upload_limit: int = 0, listen_port: int = 6881, dht_port: int = 6881) -> list:
    """Build aria2c args for full BitTorrent passthrough + seeding. (engine=aria2c)."""
    args = []
    args.append("--enable-dht=" + ("true" if enable_dht else "false"))
    args.append("--bt-enable-lpd=" + ("true" if enable_lpd else "false"))
    args.append("--enable-peer-exchange=" + ("true" if enable_pex else "false"))
    args.append(f"--listen-port={int(listen_port)}"); args.append(f"--dht-listen-port={int(dht_port)}")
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
            args.append("--bt-web-seed=" + ws)  # aria2 uses in-torrent web seeds; flag kept explicit
    if max_upload_limit:
        args.append(f"--max-upload-limit={int(max_upload_limit)}")
    return args


# ---------------- P4: GPG / cosign signature verification ----------------

def gpg_available() -> bool:
    return shutil.which("gpg") is not None or shutil.which("gpg2") is not None


def cosign_available() -> bool:
    return shutil.which("cosign") is not None


def gpg_verify(file_path: str, signature_path: str, keyring: Optional[str] = None) -> bool:
    """Verify `file_path` against `signature_path` with gpg. Honest False if gpg missing/fails."""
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


def cosign_verify(file_path: str, signature_path: str, key: Optional[str] = None, cert_identity: Optional[str] = None,
                  oidc_issuer: Optional[str] = None) -> bool:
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


# ---------------- P5: ffmpeg / yt-dlp post-processing ----------------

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
    """Use yt-dlp post-processors on an already-downloaded file where applicable; else ffmpeg fallback."""
    ytdlp = shutil.which("yt-dlp")
    if mode == "extract-audio" and shutil.which("ffmpeg"):
        return ffmpeg_convert(input_path, output_path, ["-vn"], timeout=timeout)
    if ytdlp:
        # `yt-dlp --exec` post on a local file isn't general; use ffmpeg for audio extract, remux for video
        if mode == "remux" and shutil.which("ffmpeg"):
            return ffmpeg_convert(input_path, output_path, ["-c", "copy"], timeout=timeout)
    return False


# ---------------- P8: service install + connect SSH tunnel ----------------

def write_service(name: str = "opendl", root: str = "Downloads", port: int = 8000, token_env: str = "OPENDL_MCP_TOKEN",
                  dest_dir: Optional[str] = None, token: str = "CHANGE_ME", dry_run: bool = True) -> dict:
    """Install a user service snippet. `dry_run=True` returns snippet; `dry_run=False` writes file (NOT auto-start)."""
    from .extras import service_plan
    plan = service_plan(name=name, root=root, port=port, token_env=token_env)
    result = {"dry_run": dry_run, **plan}
    if not dry_run:
        unit = plan["systemd_user_unit"].replace("CHANGE_ME", token)
        if os.name != "nt":
            target_dir = dest_dir or os.path.expanduser("~/.config/systemd/user")
            os.makedirs(target_dir, exist_ok=True)
            path = os.path.join(target_dir, f"{name}.service")
            with open(path, "w", encoding="utf-8") as f:
                f.write(unit)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            result["written"] = path
            result["next"] = f"systemctl --user daemon-reload && systemctl --user enable --now {name}"
        else:
            result["note"] = "Windows: run windows_scheduled_task snippet; review token"
    return result


def ssh_tunnel_command(local_port: int, remote_host: str, remote_port: int = 8000, ssh_user: Optional[str] = None,
                       ssh_port: int = 22, key: Optional[str] = None) -> str:
    """Build an SSH tunnel command to expose a remote OpenDL daemon/MCP locally. `ssh -L`. Not executed."""
    user_at = f"{ssh_user}@" if ssh_user else ""
    parts = ["ssh", "-N", "-L", f"{local_port}:127.0.0.1:{remote_port}"]
    if ssh_port != 22:
        parts += ["-p", str(ssh_port)]
    if key:
        parts += ["-i", key]
    parts.append(f"{user_at}{remote_host}")
    return " ".join(parts)


def connect_remote(host: str, token: Optional[str] = None, local_port: Optional[int] = None, ssh_user: Optional[str] = None) -> dict:
    """Remote `connect` + optional SSH tunnel. Local-only + token + TLS; never expose publicly."""
    from .extras import connect_info
    if local_port:
        # remote over SSH tunnel
        remote_host = host.split(":")[0]
        remote_port = int(host.split(":")[1]) if ":" in host else 8000
        tunnel = ssh_tunnel_command(local_port, remote_host, remote_port=remote_port, ssh_user=ssh_user)
        info = connect_info(f"127.0.0.1:{local_port}", token=token)
        info["tunnel_command"] = tunnel
        info["note"] = "run tunnel in background; local-only + token; never expose publicly; use TLS remote if not tunneled"
        return info
    return connect_info(host, token=token)
