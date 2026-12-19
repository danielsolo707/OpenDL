"""Safety for agent-controlled inputs: scheme allowlist, SSRF protection, path sandbox, no secrets.

Residual risk (documented, not silently ignored): DNS is resolved here and then
again by the HTTP client, so a hostile resolver can answer with a public address
for this check and a private one for the actual connection (DNS rebinding). The
redirect guard re-validates every hop, which narrows but does not close that
window. Run the MCP server with `--allowed-roots` + a token and do not expose it
to untrusted networks.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse

from ..core.probe import sanitize_filename


class UnsafeUrl(Exception):
    pass


class UnsafePath(Exception):
    pass


BLOCKED_HOSTNAMES = {
    "localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback",
    "metadata", "metadata.google.internal", "instance-data", "169.254.169.254",
}
DEFAULT_ALLOWED_SCHEMES = ("http", "https")
# cloud metadata / link-local + loopback + private
_BLOCKED_IPS = [
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("192.0.0.192"),
]


FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")


def ip_is_blocked(ip_str: str, *, allow_fake_ip: bool = False) -> bool:
    clean = (ip_str or "").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(clean)
    except ValueError:
        return False  # not an IP literal -> not a blocked IP
    # normalize IPv4-mapped IPv6
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if any(ip == b for b in _BLOCKED_IPS):
        return True
    if allow_fake_ip and isinstance(ip, ipaddress.IPv4Address) and ip in FAKE_IP_NETWORK:
        return False
    return (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified or ip.is_global is False
    )


def host_is_blocked(host: str, *, allow_fake_ip: bool = False) -> bool:
    if not host:
        return True
    h = host.strip().lower().rstrip(".")
    if h in BLOCKED_HOSTNAMES:
        return True
    # strip ipv6 brackets
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    # literal IP?
    try:
        if ip_is_blocked(h, allow_fake_ip=allow_fake_ip):
            return True
    except Exception:
        return True
    # resolve DNS -> check every returned address
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True  # cannot resolve -> block
    for info in infos:
        sockaddr = info[4]
        if sockaddr and ip_is_blocked(str(sockaddr[0]), allow_fake_ip=allow_fake_ip):
            return True
    return False


def validate_url(
    url: str,
    *,
    allowed_schemes: tuple = DEFAULT_ALLOWED_SCHEMES,
    allow_private: bool = False,
    allow_torrent: bool = False,
    allow_embedded_credentials: bool = False,
    allow_fake_ip: bool = False,
) -> str:
    if not url or not isinstance(url, str):
        raise UnsafeUrl("empty url")
    raw = url.strip()
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise UnsafeUrl("control characters in url not allowed")
    p = urlparse(raw)
    if "\\" in (p.netloc or ""):
        raise UnsafeUrl("backslash in url authority not allowed")
    scheme = p.scheme.lower()
    if scheme not in allowed_schemes and not (allow_torrent and scheme == "magnet"):
        raise UnsafeUrl(f"scheme not allowed: {scheme!r}")
    if scheme == "file":
        raise UnsafeUrl("file:// not allowed for agent downloads")
    if scheme == "magnet":
        return url  # magnet has no host; allowed only when in allowed_schemes
    host = p.hostname
    if not host:
        raise UnsafeUrl("no host in url")
    if not allow_embedded_credentials and (p.username or p.password):
        raise UnsafeUrl("embedded credentials in url not allowed")
    if not allow_private and host_is_blocked(host, allow_fake_ip=allow_fake_ip):
        raise UnsafeUrl(f"blocked host (SSRF protection): {host}")
    return url


def _inside(root: str, path: str) -> bool:
    root_abs = os.path.abspath(root)
    root_real = os.path.realpath(root_abs)
    path_real = os.path.realpath(os.path.abspath(path))
    root_cmp = os.path.normcase(root_real)
    path_cmp = os.path.normcase(path_real)
    return path_cmp == root_cmp or path_cmp.startswith(root_cmp + os.sep)


def is_inside_root(root: str, path: str) -> bool:
    """True if `path` is `root` or below it, after resolving symlinks."""
    return _inside(root, path)


def safe_output_path(root: str, name: str) -> str:
    """Confine `name` inside `root`. No traversal, no absolute, no reserved names."""
    root = os.path.abspath(root)
    name = sanitize_filename(name or "download")
    dest = os.path.abspath(os.path.join(root, name))
    if not _inside(root, dest):
        raise UnsafePath(f"path escapes root: {name}")
    return dest


def assert_inside_root(root: str, path: str) -> str:
    root = os.path.abspath(root)
    dest = os.path.abspath(path)
    if not _inside(root, dest):
        raise UnsafePath(f"path outside allowed root: {path}")
    return dest

