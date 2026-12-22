"""Shared stdlib networking, SOCKS/HTTP proxy tunneling, formatting, and time-window utilities for OpenDL."""
from __future__ import annotations

import base64
import datetime
import http.client
import ipaddress
import math
import os
import re
import socket
import ssl
import struct
import threading
import time
import urllib.request
from typing import Any, Optional
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlparse, urlunparse

DEFAULT_USER_AGENT = "OpenDL/0.1"
_UNESCAPED_PCT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_FAMILY_CACHE_LOCK = threading.Lock()
_FAMILY_CACHE: dict[str, tuple[int, float]] = {}
_FAMILY_CACHE_TTL = 300.0


def normalize_iri(url: str) -> str:
    """Normalize an IRI/URL so spaces, Unicode hosts/paths, and raw brackets are valid ASCII HTTP URLs.

    Preserves existing `%XX` escapes without double-encoding, encodes raw `%`, spaces, `[`/`]`,
    and non-ASCII characters in path/query, and Punycode-encodes internationalized hostnames.
    """
    raw = str(url or "").strip().replace("\r", "").replace("\n", "")
    if not raw or "://" not in raw:
        return raw
    try:
        p = urlparse(raw)
    except ValueError:
        return raw
    scheme = (p.scheme or "").lower()
    if scheme not in ("http", "https", "ftp", "sftp"):
        return raw

    netloc = p.netloc
    try:
        host = p.hostname
        if host:
            try:
                host.encode("ascii")
                ascii_host = host
            except UnicodeEncodeError:
                ascii_host = host.encode("idna").decode("ascii")
            if ":" in ascii_host and not ascii_host.startswith("["):
                ascii_host = f"[{ascii_host}]"
            userinfo = ""
            if p.username is not None:
                u = quote(_UNESCAPED_PCT_RE.sub("%25", p.username), safe="-._~!$&'()*+,;=%")
                if p.password is not None:
                    pw = quote(_UNESCAPED_PCT_RE.sub("%25", p.password), safe="-._~!$&'()*+,;=%")
                    userinfo = f"{u}:{pw}@"
                else:
                    userinfo = f"{u}@"
            port_part = f":{p.port}" if p.port is not None else ""
            netloc = f"{userinfo}{ascii_host}{port_part}"
    except Exception:
        netloc = p.netloc

    path = quote(_UNESCAPED_PCT_RE.sub("%25", p.path or ""), safe="/:@!$&'()*+,;=-._~%")
    params = quote(_UNESCAPED_PCT_RE.sub("%25", p.params or ""), safe="/:@!$&'()*+,;=-._~%")
    query = quote(_UNESCAPED_PCT_RE.sub("%25", p.query or ""), safe="/:@!$&'()*+,;=-._~?%=#")
    frag = quote(_UNESCAPED_PCT_RE.sub("%25", p.fragment or ""), safe="/:@!$&'()*+,;=-._~?%=")
    return urlunparse((scheme, netloc, path, params, query, frag))


def _remember_family(host: str, family: int) -> None:
    if not host:
        return
    with _FAMILY_CACHE_LOCK:
        if len(_FAMILY_CACHE) > 256:
            now = time.monotonic()
            stale = [k for k, (_, exp) in _FAMILY_CACHE.items() if exp <= now]
            for k in stale:
                _FAMILY_CACHE.pop(k, None)
        _FAMILY_CACHE[host.lower()] = (family, time.monotonic() + _FAMILY_CACHE_TTL)


def _cached_family(host: str) -> Optional[int]:
    if not host:
        return None
    with _FAMILY_CACHE_LOCK:
        entry = _FAMILY_CACHE.get(host.lower())
        if entry is None:
            return None
        fam, exp = entry
        if time.monotonic() > exp:
            _FAMILY_CACHE.pop(host.lower(), None)
            return None
        return fam


def create_connection_fast(
    address: tuple[str, int],
    timeout: Any = None,
    source_address: Optional[tuple[str, int]] = None,
    *,
    happy_eyeballs_delay: float = 0.25,
) -> socket.socket:
    """Connect with lightweight Happy Eyeballs (RFC 8305) to avoid 20-30s stalls on broken IPv6 routes."""
    host, port = address
    raw_t = timeout
    eff_t: Optional[float] = None if (raw_t is None or raw_t is getattr(socket, "_GLOBAL_DEFAULT_TIMEOUT", None)) else float(raw_t)

    # Fast path for loopback / IP literals: no dual-stack racing needed.
    if is_loopback_host(host):
        return socket.create_connection((host, port), timeout=eff_t, source_address=source_address)
    try:
        ipaddress.ip_address(host.strip("[]"))
        return socket.create_connection((host, port), timeout=eff_t, source_address=source_address)
    except ValueError:
        pass

    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    if not infos:
        raise OSError(f"getaddrinfo returned empty list for {host}:{port}")

    v4 = [info for info in infos if info[0] == socket.AF_INET]
    v6 = [info for info in infos if info[0] == socket.AF_INET6]

    # Single-stack host: connect directly with standard semantics.
    if not v4 or not v6:
        last_err: Optional[OSError] = None
        for af, socktype, proto, _canon, sa in infos:
            s: Optional[socket.socket] = None
            try:
                s = socket.socket(af, socktype, proto)
                if eff_t is not None:
                    s.settimeout(eff_t)
                if source_address:
                    s.bind(source_address)
                s.connect(sa)
                _remember_family(host, af)
                return s
            except OSError as exc:
                last_err = exc
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
        raise last_err or OSError(f"could not connect to {host}:{port}")

    # Dual-stack host: prefer recently working family, race alternate family after `happy_eyeballs_delay`.
    pref = _cached_family(host)
    primary = v4 if pref == socket.AF_INET else v6
    secondary = v6 if pref == socket.AF_INET else v4

    lock = threading.Lock()
    done_ev = threading.Event()
    winner: list[Optional[socket.socket]] = [None]
    winner_fam: list[int] = [0]
    errs: list[OSError] = []

    def _attempt(candidates: list[Any], start_delay: float) -> None:
        if start_delay > 0.0 and done_ev.wait(start_delay):
            return
        for af, socktype, proto, _canon, sa in candidates:
            if done_ev.is_set():
                return
            s: Optional[socket.socket] = None
            try:
                s = socket.socket(af, socktype, proto)
                if eff_t is not None:
                    s.settimeout(eff_t)
                if source_address:
                    s.bind(source_address)
                s.connect(sa)
                with lock:
                    if winner[0] is None:
                        winner[0] = s
                        winner_fam[0] = af
                        done_ev.set()
                        return
                try:
                    s.close()
                except OSError:
                    pass
                return
            except OSError as exc:
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
                with lock:
                    errs.append(exc)

    t1 = threading.Thread(target=_attempt, args=(primary, 0.0), daemon=True)
    t2 = threading.Thread(target=_attempt, args=(secondary, max(0.05, float(happy_eyeballs_delay))), daemon=True)
    t1.start()
    t2.start()

    wait_cap = (eff_t + 1.0) if eff_t is not None else 35.0
    deadline = time.monotonic() + wait_cap
    while not done_ev.is_set():
        if not t1.is_alive() and not t2.is_alive():
            break
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        done_ev.wait(min(0.05, rem))

    with lock:
        sock = winner[0]
        fam = winner_fam[0]
        first_err = errs[0] if errs else None
    if sock is not None:
        _remember_family(host, fam)
        return sock
    if first_err is not None:
        raise first_err
    raise TimeoutError(f"timed out connecting to {host}:{port}")


class ProxyConnectError(OSError):
    """Raised when connecting to or handshaking with a proxy server itself fails."""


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
        return ip.is_loopback
    except ValueError:
        return False


_SENSITIVE_QUERY_KEYS = {
    "token", "access_token", "auth", "auth_token", "apikey", "api_key", "key",
    "secret", "password", "passwd", "pwd", "sig", "signature", "sas",
    "x-amz-signature", "x-amz-security-token", "x-amz-credential",
    "cookie", "session", "sessionid", "jwt",
}


def url_has_credentials(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    raw = url.strip()
    try:
        p = urlparse(raw)
        if p.username is not None or p.password is not None:
            return True
    except Exception:
        pass
    # Also catch raw userinfo containing unescaped '#' or '?' before '@' in the authority segment.
    if "://" in raw:
        after_scheme = raw.split("://", 1)[1]
        authority = after_scheme.split("/", 1)[0]
        if "@" in authority:
            return True
    return False


def redact_url(url: str, *, redact_query: bool = False) -> str:
    """Strip password/userinfo (and optionally sensitive query params) from a URL."""
    if not url or not isinstance(url, str):
        return ""
    raw = url.strip()
    if "://" in raw:
        scheme_part, rest = raw.split("://", 1)
        if "/" in rest:
            auth_part, tail = rest.split("/", 1)
            tail = "/" + tail
        else:
            auth_part, tail = rest, ""
        if "@" in auth_part:
            userinfo, hostport = auth_part.rsplit("@", 1)
            # Only use this fallback when urlparse would mis-split unescaped '#'/'?' inside userinfo.
            if "#" in userinfo or "?" in userinfo:
                if redact_query:
                    return f"{scheme_part}://{hostport}{tail}"
                if ":" in userinfo:
                    uname = userinfo.split(":", 1)[0]
                    return f"{scheme_part}://{uname}:***@{hostport}{tail}"
                return f"{scheme_part}://***@{hostport}{tail}"
    try:
        p = urlparse(raw)
    except Exception:
        return raw
    if not p.scheme or not p.netloc:
        return raw
    host = p.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host
    if p.port is not None:
        netloc = f"{netloc}:{p.port}"
    if p.username is not None or p.password is not None:
        if redact_query:
            # In redacted DTOs (e.g. MCP), strip userinfo completely.
            pass
        elif p.username is not None and p.password is not None:
            netloc = f"{p.username}:***@{netloc}"
        elif p.username is not None:
            netloc = f"***@{netloc}"
        else:
            netloc = f"***@{netloc}"
    query = p.query
    if redact_query and query:
        pairs = parse_qsl(query, keep_blank_values=True)
        cleaned = []
        changed = False
        for k, v in pairs:
            if k.lower() in _SENSITIVE_QUERY_KEYS:
                cleaned.append((k, "REDACTED"))
                changed = True
            else:
                cleaned.append((k, v))
        if changed:
            query = urlencode(cleaned)
    return urlunparse((p.scheme, netloc, p.path, p.params, query, p.fragment))


def is_loopback_url(url: str) -> bool:
    try:
        return is_loopback_host(urlparse(url).hostname or "")
    except Exception:
        return False


def _normalize_proxy_url(purl: Optional[str]) -> Optional[str]:
    if not purl or not str(purl).strip():
        return None
    s = str(purl).strip()
    if "://" not in s:
        s = "http://" + s
    p = urlparse(s)
    scheme = p.scheme.lower()
    if scheme == "socks":
        s = "socks5://" + s[len("socks://"):]
        p = urlparse(s)
    if not p.hostname:
        return None
    return s


def _env_no_proxy_match(host: str) -> bool:
    if not host:
        return False
    raw = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    if not raw.strip():
        return False
    h = host.strip().lower().rstrip(".")
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    for item in raw.split(","):
        pat = item.strip().lower()
        if not pat:
            continue
        if pat == "*":
            return True
        pat_host = pat.split(":", 1)[0].lstrip(".")
        if h == pat_host or h.endswith("." + pat_host):
            return True
    return False


def resolve_proxy_for(
    url: str,
    *,
    explicit_proxy: Optional[str] = None,
    proxy_mode: str = "system",
    proxy_url: Optional[str] = None,
) -> Optional[str]:
    """Resolve effective proxy URL (http, https, socks5, socks4a) for `url`.

    - Loopback targets (`127.0.0.1`, `localhost`, `::1`) ALWAYS bypass proxies.
    - `explicit_proxy` (e.g. from DomainAuth) overrides `proxy_mode` unless "".
    - `proxy_mode="direct"` disables proxying; `"custom"` uses `proxy_url`;
      `"system"` reads OS/env proxies and upgrades Windows `socks4://host:port`
      to `socks5://host:port` when `socks://` shares the same endpoint.
    """
    if is_loopback_url(url):
        return None
    if explicit_proxy is not None:
        return _normalize_proxy_url(explicit_proxy) if str(explicit_proxy).strip() else None

    mode = (proxy_mode or "system").strip().lower()
    if mode in ("direct", "none"):
        return None
    if mode == "custom":
        return _normalize_proxy_url(proxy_url)

    parsed_url = urlparse(url)
    host = parsed_url.hostname or ""
    if _env_no_proxy_match(host):
        return None

    raw = urllib.request.getproxies() or {}
    if not raw:
        return None
    scheme = (parsed_url.scheme or "http").lower()
    socks_entry = raw.get("socks") or raw.get("socks5") or raw.get("socks5h")
    cand = raw.get(scheme) or raw.get("https" if scheme == "https" else "http") or socks_entry or raw.get("all")

    if cand and socks_entry:
        cp = urlparse(cand if "://" in cand else "http://" + cand)
        sp = urlparse(socks_entry if "://" in socks_entry else "socks5://" + socks_entry)
        if cp.scheme.lower() in ("socks4", "socks4a") and sp.scheme.lower() in ("socks", "socks5", "socks5h"):
            if (cp.hostname, cp.port) == (sp.hostname, sp.port):
                return _normalize_proxy_url(socks_entry)

    return _normalize_proxy_url(cand)


def safe_proxies_for(url: str, *, explicit_proxy: Optional[str] = None) -> dict:
    """Return urllib-compatible HTTP(S)-only proxy dict for `url`.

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


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise OSError("unexpected EOF from proxy")
        buf.extend(chunk)
    return bytes(buf)


def _proxy_host_port_creds(proxy_url: str) -> tuple[str, str, int, Optional[str], Optional[str]]:
    p = urlparse(proxy_url)
    scheme = p.scheme.lower()
    host = p.hostname or ""
    if p.port:
        port = p.port
    elif scheme == "https":
        port = 443
    elif scheme.startswith("socks"):
        port = 1080
    else:
        port = 8080
    user = unquote(p.username) if p.username is not None else None
    pwd = unquote(p.password) if p.password is not None else None
    return scheme, host, port, user, pwd


def open_socks5_socket(
    host: str,
    port: int,
    proxy_host: str,
    proxy_port: int,
    timeout: float = 30,
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> socket.socket:
    try:
        sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    except OSError as exc:
        raise ProxyConnectError(f"cannot reach SOCKS5 proxy {proxy_host}:{proxy_port}: {exc}") from exc

    try:
        sock.settimeout(timeout)
        if username is not None:
            sock.sendall(b"\x05\x02\x00\x02")
        else:
            sock.sendall(b"\x05\x01\x00")
        ver, method = _recv_exact(sock, 2)
        if ver != 0x05:
            raise ProxyConnectError(f"invalid SOCKS5 greeting version: {ver}")
        if method == 0x02:
            if username is None:
                raise ProxyConnectError("SOCKS5 proxy requires authentication")
            ub = username.encode("utf-8")[:255]
            pb = (password or "").encode("utf-8")[:255]
            sock.sendall(bytes([0x01, len(ub)]) + ub + bytes([len(pb)]) + pb)
            aver, astatus = _recv_exact(sock, 2)
            if aver != 0x01 or astatus != 0x00:
                raise ProxyConnectError("SOCKS5 authentication failed")
        elif method != 0x00:
            raise ProxyConnectError(f"SOCKS5 proxy rejected auth method: {method}")

        clean_host = host.strip("[]")
        addr_part = None
        try:
            ip = ipaddress.ip_address(clean_host)
            if ip.version == 4:
                addr_part = b"\x01" + ip.packed
            else:
                addr_part = b"\x04" + ip.packed
        except ValueError:
            hb = clean_host.encode("idna")
            if len(hb) > 255:
                raise OSError(f"hostname too long for SOCKS5: {clean_host}")
            addr_part = bytes([0x03, len(hb)]) + hb

        sock.sendall(b"\x05\x01\x00" + addr_part + struct.pack("!H", int(port)))
        rep_hdr = _recv_exact(sock, 4)
        rver, rep, _rsv, atyp = rep_hdr
        if rver != 0x05:
            raise ProxyConnectError(f"invalid SOCKS5 reply version: {rver}")
        if atyp == 0x01:
            _recv_exact(sock, 6)
        elif atyp == 0x03:
            alen = _recv_exact(sock, 1)[0]
            _recv_exact(sock, alen + 2)
        elif atyp == 0x04:
            _recv_exact(sock, 18)
        else:
            raise ProxyConnectError(f"unknown SOCKS5 ATYP: {atyp}")
        if rep != 0x00:
            raise OSError(f"SOCKS5 connect to {host}:{port} failed (reply={rep})")
        return sock
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise


def open_socks4a_socket(
    host: str,
    port: int,
    proxy_host: str,
    proxy_port: int,
    timeout: float = 30,
) -> socket.socket:
    try:
        sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    except OSError as exc:
        raise ProxyConnectError(f"cannot reach SOCKS4a proxy {proxy_host}:{proxy_port}: {exc}") from exc

    try:
        sock.settimeout(timeout)
        clean_host = host.strip("[]")
        ip_obj = None
        try:
            ip_obj = ipaddress.ip_address(clean_host)
        except ValueError:
            ip_obj = None
        if ip_obj is not None:
            if ip_obj.version != 4:
                raise OSError("IPv6 unsupported in SOCKS4a")
            sock.sendall(b"\x04\x01" + struct.pack("!H", int(port)) + ip_obj.packed + b"\x00")
        else:
            hb = clean_host.encode("idna")
            sock.sendall(b"\x04\x01" + struct.pack("!H", int(port)) + b"\x00\x00\x00\x01\x00" + hb + b"\x00")
        resp = _recv_exact(sock, 8)
        if resp[1] != 0x5A:
            raise OSError(f"SOCKS4a connect to {host}:{port} failed (code={resp[1]})")
        return sock
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise


def open_http_connect_socket(
    host: str,
    port: int,
    proxy_host: str,
    proxy_port: int,
    timeout: float = 30,
    username: Optional[str] = None,
    password: Optional[str] = None,
    proxy_ssl: bool = False,
) -> socket.socket:
    try:
        sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
        if proxy_ssl:
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(sock, server_hostname=proxy_host)
    except OSError as exc:
        raise ProxyConnectError(f"cannot reach HTTP proxy {proxy_host}:{proxy_port}: {exc}") from exc

    try:
        sock.settimeout(timeout)
        if "\r" in host or "\n" in host:
            raise OSError("invalid proxy CONNECT host containing newline")
        target = f"[{host}]:{port}" if ":" in host and not host.startswith("[") else f"{host}:{port}"
        lines = [f"CONNECT {target} HTTP/1.1", f"Host: {target}"]
        if username is not None:
            token = base64.b64encode(f"{username}:{password or ''}".encode("utf-8")).decode("ascii")
            lines.append(f"Proxy-Authorization: Basic {token}")
        lines.append("Proxy-Connection: keep-alive")
        lines.append("")
        lines.append("")
        sock.sendall("\r\n".join(lines).encode("latin-1"))

        # Read 1 byte at a time until header terminator so tunneled payload bytes after \r\n\r\n are never lost.
        buf = bytearray()
        while len(buf) < 65536:
            ch = sock.recv(1)
            if not ch:
                break
            buf.extend(ch)
            if buf.endswith(b"\r\n\r\n"):
                break
        head = bytes(buf).split(b"\r\n\r\n", 1)[0].decode("latin-1", errors="replace")
        status_line = head.splitlines()[0] if head else ""
        parts = status_line.split(None, 2)
        code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
        if code == 407:
            raise ProxyConnectError(f"HTTP 407 Proxy Authentication Required for {target}: {status_line}")
        if code != 200:
            raise ProxyConnectError(f"HTTP CONNECT proxy failed for {target}: {status_line or 'empty response'}")
        return sock
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise


def open_proxied_socket(host: str, port: int, proxy_url: str, timeout: float = 30) -> socket.socket:
    scheme, phost, pport, user, pwd = _proxy_host_port_creds(proxy_url)
    if scheme in ("socks5", "socks5h", "socks"):
        return open_socks5_socket(host, port, phost, pport, timeout=timeout, username=user, password=pwd)
    if scheme in ("socks4", "socks4a"):
        return open_socks4a_socket(host, port, phost, pport, timeout=timeout)
    if scheme in ("http", "https"):
        return open_http_connect_socket(
            host, port, phost, pport, timeout=timeout,
            username=user, password=pwd, proxy_ssl=(scheme == "https"),
        )
    raise ValueError(f"unsupported proxy scheme: {scheme!r}")


_DEFAULT_SOCKET_TIMEOUT: Any = getattr(socket, "_GLOBAL_DEFAULT_TIMEOUT", None)


class ProxiedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection supporting SOCKS5, SOCKS4a, and HTTP(S) proxies."""

    def __init__(self, host, port=None, timeout=_DEFAULT_SOCKET_TIMEOUT,
                 source_address=None, blocksize=8192, *,
                 proxy_url: Optional[str] = None, allow_direct_fallback: bool = False):
        super().__init__(host, port=port, timeout=timeout, source_address=source_address, blocksize=blocksize)
        self._proxy_url = proxy_url
        self._allow_direct_fallback = allow_direct_fallback
        self._http_proxy_active = False

    def connect(self):
        raw_t = self.timeout
        t: float = 30.0 if (raw_t is _DEFAULT_SOCKET_TIMEOUT or raw_t is None) else float(raw_t)
        src_addr = getattr(self, "source_address", None)
        if not self._proxy_url:
            self.sock = create_connection_fast((self.host, self.port), timeout=t, source_address=src_addr)
            return
        scheme, phost, pport, _u, _p = _proxy_host_port_creds(self._proxy_url)
        if scheme in ("http", "https"):
            try:
                sock = create_connection_fast((phost, pport), timeout=t, source_address=src_addr)
                if scheme == "https":
                    ctx = ssl.create_default_context()
                    sock = ctx.wrap_socket(sock, server_hostname=phost)
                self.sock = sock
                self._http_proxy_active = True
                return
            except OSError:
                if not self._allow_direct_fallback:
                    raise
                self._http_proxy_active = False
                self.sock = create_connection_fast((self.host, self.port), timeout=t, source_address=src_addr)
                return
        try:
            self.sock = open_proxied_socket(self.host, self.port, self._proxy_url, timeout=t)
        except ProxyConnectError:
            if not self._allow_direct_fallback:
                raise
            self.sock = create_connection_fast((self.host, self.port), timeout=t, source_address=src_addr)

    def putrequest(self, method, url, skip_host=False, skip_accept_encoding=False):
        if self._proxy_url and self.sock is None:
            self.connect()
        if self._proxy_url and self._http_proxy_active and url.startswith("/"):
            host_part = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
            port_part = "" if self.port == 80 else f":{self.port}"
            url = f"http://{host_part}{port_part}{url}"
        super().putrequest(method, url, skip_host=skip_host, skip_accept_encoding=skip_accept_encoding)
        if self._proxy_url and self._http_proxy_active:
            _sch, _ph, _pp, user, pwd = _proxy_host_port_creds(self._proxy_url)
            if user is not None:
                tok = base64.b64encode(f"{user}:{pwd or ''}".encode("utf-8")).decode("ascii")
                self.putheader("Proxy-Authorization", f"Basic {tok}")


class ProxiedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection supporting SOCKS5, SOCKS4a, and HTTP(S) CONNECT proxies."""

    def __init__(self, host, port=None, *, context=None,
                 timeout=_DEFAULT_SOCKET_TIMEOUT, source_address=None, blocksize=8192,
                 proxy_url: Optional[str] = None, allow_direct_fallback: bool = False):
        super().__init__(host, port=port, context=context, timeout=timeout,
                         source_address=source_address, blocksize=blocksize)
        self._proxy_url = proxy_url
        self._allow_direct_fallback = allow_direct_fallback

    def connect(self):
        raw_t = self.timeout
        t: float = 30.0 if (raw_t is _DEFAULT_SOCKET_TIMEOUT or raw_t is None) else float(raw_t)
        src_addr = getattr(self, "source_address", None)
        if not self._proxy_url:
            raw_sock = create_connection_fast((self.host, self.port), timeout=t, source_address=src_addr)
        else:
            try:
                raw_sock = open_proxied_socket(self.host, self.port, self._proxy_url, timeout=t)
            except ProxyConnectError:
                if not self._allow_direct_fallback:
                    raise
                raw_sock = create_connection_fast((self.host, self.port), timeout=t, source_address=src_addr)
        try:
            ctx = getattr(self, "_context", None) or ssl.create_default_context()
            self.sock = ctx.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            try:
                raw_sock.close()
            except Exception:
                pass
            raise


class _ProxiedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, *, explicit_proxy: Optional[str] = None,
                 proxy_mode: str = "system", proxy_url: Optional[str] = None):
        super().__init__()
        self._explicit_proxy = explicit_proxy
        self._proxy_mode = proxy_mode
        self._proxy_url = proxy_url

    def http_open(self, req):
        purl = resolve_proxy_for(
            req.full_url, explicit_proxy=self._explicit_proxy,
            proxy_mode=self._proxy_mode, proxy_url=self._proxy_url,
        )
        fallback = (self._explicit_proxy is None and (self._proxy_mode or "system").lower() == "system")
        return self.do_open(
            lambda host, **kw: ProxiedHTTPConnection(host, proxy_url=purl, allow_direct_fallback=fallback, **kw),
            req,
        )


class _ProxiedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, context=None, *, explicit_proxy: Optional[str] = None,
                 proxy_mode: str = "system", proxy_url: Optional[str] = None):
        super().__init__(context=context)
        self._explicit_proxy = explicit_proxy
        self._proxy_mode = proxy_mode
        self._proxy_url = proxy_url

    def https_open(self, req):
        purl = resolve_proxy_for(
            req.full_url, explicit_proxy=self._explicit_proxy,
            proxy_mode=self._proxy_mode, proxy_url=self._proxy_url,
        )
        fallback = (self._explicit_proxy is None and (self._proxy_mode or "system").lower() == "system")
        return self.do_open(
            lambda host, **kw: ProxiedHTTPSConnection(host, proxy_url=purl, allow_direct_fallback=fallback, **kw),
            req,
            context=getattr(self, "_context", None),
        )


def build_safe_opener(
    url: str,
    *handlers,
    proxy: Optional[str] = None,
    ssl_context=None,
    proxy_mode: str = "system",
    proxy_url: Optional[str] = None,
):
    all_handlers = [
        urllib.request.ProxyHandler({}),
        _ProxiedHTTPHandler(explicit_proxy=proxy, proxy_mode=proxy_mode, proxy_url=proxy_url),
        _ProxiedHTTPSHandler(context=ssl_context, explicit_proxy=proxy, proxy_mode=proxy_mode, proxy_url=proxy_url),
    ]
    all_handlers.extend(handlers)
    return urllib.request.build_opener(*all_handlers)


def urlopen_safe(
    req_or_url,
    *,
    timeout: float = 30,
    handlers=(),
    proxy: Optional[str] = None,
    ssl_context=None,
    proxy_mode: str = "system",
    proxy_url: Optional[str] = None,
):
    url = req_or_url.full_url if isinstance(req_or_url, urllib.request.Request) else str(req_or_url)
    opener = build_safe_opener(
        url, *handlers, proxy=proxy, ssl_context=ssl_context,
        proxy_mode=proxy_mode, proxy_url=proxy_url,
    )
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
        if isinstance(text, float) and (math.isnan(text) or math.isinf(text)):
            raise ValueError("byte limit must be finite")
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
    if math.isnan(val) or math.isinf(val):
        raise ValueError("byte limit must be finite")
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
