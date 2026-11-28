"""Shared stdlib networking, formatting, and time-window utilities for OpenDL."""
from __future__ import annotations

import datetime
import ipaddress
import ssl
import time
import urllib.request
from typing import Optional
from urllib.parse import urlparse


def is_loopback_host(host: str) -> bool:
    if not host:
        return False
    h = host.strip().lower().rstrip(".")
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if h in ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        return False


def is_loopback_url(url: str) -> bool:
    try:
        return is_loopback_host(urlparse(url).hostname or "")
    except Exception:
        return False


def safe_proxies_for(url: str, *, explicit_proxy: Optional[str] = None) -> dict:
    """Return urllib-compatible proxy dict for `url`.

    - Loopback targets (`127.0.0.1`, `localhost`, `::1`) ALWAYS bypass proxies.
    - Unsupported system proxy schemes (e.g., `socks4://`, `socks5://` from Windows
      registry) are filtered out so stdlib `urllib.request` never fails with
      `unknown url type: socks4`.
    """
    if explicit_proxy is not None:
        if not explicit_proxy:
            return {}
        return {"http": explicit_proxy, "https": explicit_proxy}
    if is_loopback_url(url):
        return {}
    raw = urllib.request.getproxies()
    out = {}
    for scheme, purl in raw.items():
        if not purl:
            continue
        pscheme = urlparse(purl).scheme.lower()
        if pscheme in ("http", "https"):
            out[scheme] = purl
    return out


def build_safe_opener(url: str, *handlers, proxy: Optional[str] = None, ssl_context=None):
    all_handlers = [urllib.request.ProxyHandler(safe_proxies_for(url, explicit_proxy=proxy))]
    if ssl_context is not None:
        all_handlers.append(urllib.request.HTTPSHandler(context=ssl_context))
    all_handlers.extend(handlers)
    return urllib.request.build_opener(*all_handlers)


def urlopen_safe(req_or_url, *, timeout: float = 30, handlers=(), proxy: Optional[str] = None, ssl_context=None):
    url = req_or_url.full_url if isinstance(req_or_url, urllib.request.Request) else str(req_or_url)
    opener = build_safe_opener(url, *handlers, proxy=proxy, ssl_context=ssl_context)
    return opener.open(req_or_url, timeout=timeout)


def ssl_context_for(auth, url: str) -> Optional[ssl.SSLContext]:
    """Build an optional SSLContext from a `DomainAuth`-like object."""
    if auth is None:
        return None
    verify = True
    if hasattr(auth, "tls_verify_for"):
        verify = bool(auth.tls_verify_for(url))
    host = (urlparse(url).hostname or "").lower()
    tls_cfg = getattr(auth, "client_tls", {}).get(host) if hasattr(auth, "client_tls") else None
    if not verify:
        ctx = ssl._create_unverified_context()
    elif tls_cfg and tls_cfg.get("cafile"):
        ctx = ssl.create_default_context(cafile=tls_cfg["cafile"])
    elif tls_cfg:
        ctx = ssl.create_default_context()
    else:
        return None
    if tls_cfg and tls_cfg.get("certfile"):
        ctx.load_cert_chain(tls_cfg["certfile"], tls_cfg.get("keyfile"))
    return ctx


def format_bytes(n: float) -> str:
    n = float(max(0.0, n))
    for u in ("B", "K", "M", "G", "T"):
        if n < 1024 or u == "T":
            return f"{int(n)}B" if u == "B" and n == int(n) else f"{n:.1f}{u}"
        n /= 1024.0
    return f"{n:.1f}P"


def parse_bytes(text) -> int:
    """Parse human byte counts like '500K', '2.5M', '1G', '0', 'unlimited' -> int bytes."""
    if text is None:
        return 0
    if isinstance(text, (int, float)):
        v = int(text)
        if v < 0:
            raise ValueError("byte limit cannot be negative")
        return v
    s = str(text).strip().lower()
    if not s or s in ("0", "none", "unlimited", "-"):
        return 0
    s = s.removesuffix("/s").removesuffix("bps").strip()
    if s.endswith("ib"):
        s = s[:-2]
    elif s.endswith("b") and len(s) >= 2 and s[-2].isalpha():
        s = s[:-1]
    elif s.endswith("b") and len(s) >= 2 and s[-2].isdigit():
        s = s[:-1]
    mults = {"k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4, "p": 1024 ** 5}
    mult = 1
    if s and s[-1] in mults:
        mult = mults[s[-1]]
        s = s[:-1].strip()
    val = float(s)
    if val < 0:
        raise ValueError("byte limit cannot be negative")
    return int(val * mult)


def format_eta(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "-"
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m{s:02d}s"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h}h{m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d{h}h"


def parse_hm(s: str) -> tuple[int, int]:
    parts = s.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"invalid HH:MM: {s!r}")
    h, m = int(parts[0]), int(parts[1])
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"HH:MM out of range: {s!r}")
    return h, m


def in_time_window(start_hm: Optional[str], stop_hm: Optional[str], now=None) -> bool:
    """Whether `now` (datetime, struct_time, or local now) falls inside start..stop."""
    if not start_hm or not stop_hm:
        return True
    try:
        sh, sm = parse_hm(start_hm)
        eh, em = parse_hm(stop_hm)
    except Exception:
        return True
    if now is None:
        t = time.localtime()
        cur = t.tm_hour * 60 + t.tm_min
    elif isinstance(now, datetime.datetime):
        cur = now.hour * 60 + now.minute
    else:
        cur = now.tm_hour * 60 + now.tm_min
    a, b = sh * 60 + sm, eh * 60 + em
    return a <= cur <= b if a <= b else (cur >= a or cur <= b)
