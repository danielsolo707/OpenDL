"""Extra OpenDL features: mirrors, checksum manifests, archive extraction,
notifications, metrics, watch-folder, RSS/Atom, profiles, remote connect, service."""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
import zipfile
from typing import Callable, Optional
from urllib.parse import urlparse
from urllib.request import Request

from ..core.errors import DownloadPaused
from ..core.net import urlopen_safe

_ARCHIVE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")


# ---------------- mirrors / failover ----------------

def download_with_mirrors(engine, urls, dest, **kw) -> str:
    """Try each mirror URL in order; return first success."""
    stop_event = kw.get("stop_event")
    pause_event = kw.get("pause_event")
    redirect_guard = kw.get("redirect_guard")
    last = None
    first = True
    for u in urls:
        if not u:
            continue
        if stop_event is not None and stop_event.is_set():
            raise RuntimeError("canceled")
        if kw.get("release_on_pause") and pause_event is not None and pause_event.is_set():
            raise DownloadPaused("paused")
        call_kw = dict(kw)
        if not first:
            # Never reuse probe_info (final_url/etag) from a previous failed mirror.
            call_kw.pop("probe_info", None)
            if redirect_guard is not None and not redirect_guard(u):
                last = RuntimeError(f"blocked mirror url: {u}")
                continue
        first = False
        try:
            return engine.download(u, dest, **call_kw)
        except DownloadPaused:
            raise
        except Exception as e:  # noqa
            if stop_event is not None and stop_event.is_set():
                raise
            if kw.get("release_on_pause") and pause_event is not None and pause_event.is_set():
                raise DownloadPaused("paused") from e
            last = e
            for suf in (".part", ".opendl", ".opendl-parts"):
                p = dest + suf
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                elif os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            if os.path.exists(dest):
                try:
                    os.remove(dest)
                except OSError:
                    pass
    from ..core.errors import ChecksumMismatchError
    if isinstance(last, ChecksumMismatchError):
        raise last
    raise RuntimeError(f"all mirrors failed; last error: {last}")


def sort_mirrors_fastest(urls: list, timeout: float = 3.0) -> list:
    """Sort mirrors by time-to-first-byte (best-effort). Unreachable go last."""
    scored = []
    for u in urls:
        t = time.time()
        ok = False
        try:
            req = Request(u, method="HEAD", headers={"User-Agent": "OpenDL"})
            with urlopen_safe(req, timeout=timeout) as r:
                ok = 200 <= r.status < 400
        except Exception:
            try:
                req = Request(u, headers={"Range": "bytes=0-0", "User-Agent": "OpenDL"})
                with urlopen_safe(req, timeout=timeout) as r:
                    ok = r.status in (200, 206)
            except Exception:
                ok = False
        scored.append((0 if ok else 1, time.time() - t, u))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [u for _, _, u in scored]


# ---------------- checksum manifests ----------------

def parse_manifest(text: str) -> dict:
    """Parse sha256sum-style manifests (`<hex>  <name>`), `md5sum`, `SHSUMS`, `*name`."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{32,128})\s+[* ](.+)$", line)
        if m:
            out[os.path.basename(m.group(2).strip())] = m.group(1).lower()
            continue
        m = re.match(r"^(.+?)\s*[:=]\s*([0-9a-fA-F]{32,128})\s*$", line)
        if m:
            out[os.path.basename(m.group(1).strip())] = m.group(2).lower()
    return out


def find_checksum(filename: str, manifest_text: str) -> Optional[str]:
    m = parse_manifest(manifest_text)
    base = os.path.basename(filename)
    return m.get(base) or m.get(filename) or m.get(base.lower())


def fetch_manifest(url: str, timeout: int = 30) -> str:
    with urlopen_safe(Request(url, headers={"User-Agent": "OpenDL"}), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def verify_with_manifest(file_path: str, manifest_text: str, checksum_type: str = "sha256") -> bool:
    from ..engine.http import file_checksum
    want = find_checksum(file_path, manifest_text)
    if not want:
        return False
    return file_checksum(file_path, checksum_type).lower() == want.lower()


def find_companion_manifests(file_path: str) -> list:
    """Find `<file>.sha256`, `<file>.md5`, `SHSUMS`, `SHA256SUMS`, `*.sums` next to file."""
    d = os.path.dirname(os.path.abspath(file_path)) or "."
    base = os.path.basename(file_path)
    pats = [base + ".sha256", base + ".sha256sum", base + ".md5", base + ".sha1",
            "SHSUMS", "SHA256SUMS", "SHA256SUMS.txt", "SHA512SUMS", "MD5SUMS", "sha256sums.txt", "*.sums"]
    found = []
    for pat in pats:
        found += glob.glob(os.path.join(d, pat))
    return sorted(set(found))


# ---------------- archive extraction / post-processing ----------------

def extract_archive(archive: str, dest: Optional[str] = None) -> str:
    """Safely extract zip/tar.* (no path traversal or symlink escape). Returns dest dir."""
    import stat as _stat
    dest = os.path.realpath(os.path.abspath(dest or os.path.dirname(os.path.abspath(archive)) or "."))
    os.makedirs(dest, exist_ok=True)
    dest_cmp = os.path.normcase(dest)
    low = archive.lower()

    def _safe(member_name: str) -> bool:
        target = os.path.realpath(os.path.abspath(os.path.join(dest, member_name)))
        t_cmp = os.path.normcase(target)
        return t_cmp == dest_cmp or t_cmp.startswith(dest_cmp + os.sep)

    if low.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                if not _safe(info.filename):
                    raise ValueError(f"unsafe member in archive: {info.filename}")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == _stat.S_IFLNK:
                    raise ValueError(f"symlinks are not allowed in archives: {info.filename}")
            z.extractall(dest)
    elif low.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")):
        with tarfile.open(archive) as t:
            members = []
            for m in t.getmembers():
                if not _safe(m.name):
                    raise ValueError(f"unsafe member in archive: {m.name}")
                if m.issym() or m.islnk():
                    raise ValueError(f"links are not allowed in archives: {m.name}")
                if m.isdev() or m.isfifo():
                    raise ValueError(f"special files are not allowed in archives: {m.name}")
                members.append(m)
            if hasattr(tarfile, "data_filter"):
                t.extractall(dest, members=members, filter="data")
            else:
                t.extractall(dest, members=members)
    else:
        raise ValueError(f"unsupported archive type: {archive}")
    return dest


def post_process(path: str, *, extract: bool = False, move_to: Optional[str] = None,
                 rename_to: Optional[str] = None, hook: Optional[str] = None) -> str:
    """Post-processing pipeline: extract -> rename -> move -> hook. Returns final path."""
    out = path
    if extract:
        if out.lower().endswith(_ARCHIVE_SUFFIXES):
            extract_archive(out)
        else:
            raise ValueError(f"unsupported archive type: {out}")
    if rename_to:
        safe_name = os.path.basename(rename_to.replace("\\", "/"))
        if not safe_name or safe_name in (".", ".."):
            raise ValueError(f"invalid rename target: {rename_to!r}")
        newp = os.path.join(os.path.dirname(out), safe_name)
        os.replace(out, newp)
        out = newp
    if move_to:
        os.makedirs(move_to, exist_ok=True)
        newp = os.path.join(move_to, os.path.basename(out))
        shutil.move(out, newp)
        out = newp
    if hook:
        env = os.environ.copy()
        env["OPENDL_FILE"] = out
        subprocess.run(hook, shell=True, env=env, stdin=subprocess.DEVNULL, check=False, timeout=300)
    return out


# ---------------- notifications ----------------

def notify_webhook(url: str, payload: dict, timeout: int = 10) -> bool:
    try:
        from urllib.parse import urlparse as _urlparse
        if _urlparse(str(url or "").strip()).scheme.lower() not in ("http", "https"):
            return False
        data = json.dumps(payload).encode()
        req = Request(url, data=data, headers={"Content-Type": "application/json"})
        with urlopen_safe(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def notify(event: str, message: str, webhook: Optional[str] = None, desktop: bool = False, **data) -> dict:
    payload = {"event": event, "message": message, "time": time.time(), **data}
    ok_webhook = notify_webhook(webhook, payload) if webhook else None
    ok_desktop = False
    if desktop:
        try:
            if os.name == "nt":
                ok_desktop = False
            else:
                ok_desktop = subprocess.run(["notify-send", "OpenDL", message], check=False).returncode == 0
        except Exception:
            ok_desktop = False
    return {"webhook": ok_webhook, "desktop": ok_desktop}


# ---------------- metrics ----------------

class Metrics:
    def __init__(self):
        self.counters: dict = {}
        self.gauges: dict = {}

    def inc(self, name: str, n: int = 1):
        self.counters[name] = self.counters.get(name, 0) + n

    def set(self, name: str, value: float):
        self.gauges[name] = value

    def render_prometheus(self) -> str:
        lines = []
        for k, v in sorted(self.counters.items()):
            lines.append(f"opendl_{k} {v}")
        for k, v in sorted(self.gauges.items()):
            lines.append(f"opendl_{k} {v}")
        return "\n".join(lines) + "\n"

    def snapshot(self) -> dict:
        return {"counters": dict(self.counters), "gauges": dict(self.gauges)}


# ---------------- watch folder / inbox ----------------

class WatchFolder:
    """Watch a directory; call `on_new` for new matching files. Returns stoppable."""

    def __init__(self, folder: str, on_new: Callable[[str], None], interval: float = 1.0,
                 url_suffixes=(".torrent", ".url", ".txt", ".magnet")):
        self.folder = os.path.abspath(folder)
        self.on_new = on_new
        self.interval = interval
        self.url_suffixes = tuple(s.lower() for s in url_suffixes) if url_suffixes else ()
        self.seen = set()
        self._stop = False

    def scan_once(self) -> list:
        os.makedirs(self.folder, exist_ok=True)
        new = []
        for name in os.listdir(self.folder):
            if self.url_suffixes and not name.lower().endswith(self.url_suffixes):
                continue
            p = os.path.join(self.folder, name)
            if not os.path.isfile(p):
                continue
            key = (p, os.path.getsize(p), int(os.path.getmtime(p)))
            if key in self.seen:
                continue
            self.seen.add(key)
            new.append(p)
            try:
                self.on_new(p)
            except Exception:
                pass
        return new

    def start(self):
        import threading
        os.makedirs(self.folder, exist_ok=True)
        self.scan_once()

        def loop():
            while not self._stop:
                try:
                    self.scan_once()
                except Exception:
                    pass
                time.sleep(self.interval)

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop = True


# ---------------- RSS / Atom ----------------

def parse_feed(xml_text: str) -> list:
    """Minimal RSS2 + Atom parser (no external deps). Returns list of {title, link, id, published}."""
    import xml.etree.ElementTree as ET
    items = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    def tag(e, name):
        for child in e:
            if child.tag.split("}")[-1].lower() == name:
                return (child.text or "").strip()
        return ""

    def link_of(e):
        v = tag(e, "link")
        if v:
            return v
        for child in e:
            if child.tag.split("}")[-1].lower() == "link":
                href = child.attrib.get("href")
                if href:
                    return href
        return tag(e, "id") or tag(e, "guid")

    for e in root.iter():
        name = e.tag.split("}")[-1].lower()
        if name == "item":
            items.append({
                "title": tag(e, "title"), "link": link_of(e),
                "id": tag(e, "guid") or link_of(e),
                "published": tag(e, "pubdate") or tag(e, "published") or tag(e, "updated"),
            })
        elif name == "entry":
            items.append({
                "title": tag(e, "title"), "link": link_of(e),
                "id": tag(e, "id") or link_of(e),
                "published": tag(e, "published") or tag(e, "updated"),
            })
    return items


def fetch_feed(url: str, timeout: int = 30) -> list:
    with urlopen_safe(Request(url, headers={"User-Agent": "OpenDL"}), timeout=timeout) as r:
        return parse_feed(r.read().decode("utf-8", "replace"))


class RssScheduler:
    """Track seen feed item ids; `new_items(url)` returns only new ones."""

    def __init__(self):
        self.seen: dict = {}

    def new_items(self, url: str) -> list:
        items = fetch_feed(url)
        key = url
        prev = set(self.seen.get(key, []))
        cur = [it.get("id") or it.get("link") for it in items if (it.get("id") or it.get("link"))]
        new = [it for it in items if (it.get("id") or it.get("link")) not in prev]
        self.seen[key] = list(prev | set(cur))
        return new


# ---------------- download profiles / per-category rules ----------------

DEFAULT_PROFILES = {
    "default": {"connections": 4, "speed_limit": 0, "backend": "auto", "checksum_type": "sha256"},
    "fast": {"connections": 16, "speed_limit": 0, "backend": "auto"},
    "gentle": {"connections": 1, "speed_limit": 500000, "backend": "auto"},
    "video": {"backend": "ytdlp", "connections": 4},
    "torrent": {"backend": "aria2", "connections": 8},
}


def get_profile(name: str, profiles: Optional[dict] = None) -> dict:
    profiles = profiles or DEFAULT_PROFILES
    return dict(profiles.get(name, DEFAULT_PROFILES["default"]))


CATEGORY_RULES = {
    "Video": {"dir": "Video", "post": ["extract=false"]},
    "Music": {"dir": "Music"},
    "Document": {"dir": "Document"},
    "Archive": {"dir": "Archive", "post": ["extract=true"]},
    "Program": {"dir": "Program"},
    "Image": {"dir": "Image"},
    "Other": {"dir": "Other"},
}


def category_rule(category: str) -> dict:
    return dict(CATEGORY_RULES.get(category, CATEGORY_RULES["Other"]))


# ---------------- remote connect ----------------

def connect_info(host: str, token: Optional[str] = None) -> dict:
    """Describe how to connect a client to a remote OpenDL daemon."""
    host = host if host.startswith("http") else f"http://{host}"
    return {
        "base_url": host.rstrip("/"),
        "mcp_url": host.rstrip("/") + "/mcp",
        "token": token,
        "headers": {"Authorization": f"Bearer {token}"} if token else {},
        "note": "local-only by default; expose only with token + TLS; tunnel SSH if remote",
    }


# ---------------- service (start on login) ----------------

def service_plan(name: str = "opendl", root: str = "Downloads", port: int = 8000, token_env: str = "OPENDL_MCP_TOKEN") -> dict:
    """Return a plan + snippets to install OpenDL MCP/daemon as a user service."""
    for field_name, val in (("name", name), ("root", root), ("token_env", token_env)):
        if any(ch in str(val) for ch in ("\r", "\n", "\x00")):
            raise ValueError(f"invalid control character in {field_name}")
    # Token is passed via environment variable (never on process argv).
    cmd = f'opendl-mcp --http --port {int(port)} --root "{root}"'
    systemd = f"""[Unit]
Description=OpenDL MCP download manager
After=network-online.target

[Service]
Type=simple
ExecStart={cmd}
Restart=on-failure
Environment={token_env}=CHANGE_ME

[Install]
WantedBy=default.target
"""
    windows_task = f'schtasks /Create /SC ONLOGON /TN "{name}" /TR "{cmd}" /F'
    return {
        "name": name, "command": cmd, "systemd_user_unit": systemd,
        "windows_scheduled_task": windows_task,
        "note": "review token + paths; token is loaded from environment (not argv); never commit secrets; `opendl service` prints snippets, does not auto-install",
    }


class DomainRateLimiter:
    """Per-domain + global token-bucket rate limiting."""

    def __init__(self, default: int = 0, per_domain: Optional[dict] = None):
        import threading
        from ..core.ratelimit import RateLimiter
        self.default = max(0, int(default))
        self.rates: dict = {k.lower(): max(0, int(v)) for k, v in (per_domain or {}).items()}
        self.limiters: dict = {}
        self._lock = threading.Lock()
        self._RateLimiter = RateLimiter

    def set(self, domain: str, rate: int):
        d = domain.lower()
        r = max(0, int(rate))
        with self._lock:
            self.rates[d] = r
            lim = self.limiters.get(d)
        if lim is not None:
            lim.set_rate(r)

    def _limiter_for(self, host: str):
        host = host.lower()
        with self._lock:
            lim = self.limiters.get(host)
            if lim is None:
                lim = self._RateLimiter(self.rates.get(host, self.default))
                self.limiters[host] = lim
            return lim

    def acquire(self, url: str, n: int, *, stop_event=None, pause_event=None) -> bool:
        host = urlparse(url).hostname or ""
        return self._limiter_for(host).acquire(n, stop_event=stop_event, pause_event=pause_event)
