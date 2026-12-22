"""Shared download error types and checksum utilities."""
from __future__ import annotations

import hashlib


class DownloadError(Exception):
    pass


class DownloadPaused(Exception):
    """Raised internally when a download cleanly yields on pause."""


class ChecksumMismatchError(DownloadError):
    """Raised when a downloaded file fails checksum verification and has been quarantined."""

    def __init__(
        self,
        message: str,
        *,
        quarantine_path: str,
        checksum_type: str,
        actual: str,
        expected: str,
    ):
        super().__init__(message)
        self.quarantine_path = quarantine_path
        self.checksum_type = checksum_type
        self.actual = actual
        self.expected = expected


def _hasher(kind: str):
    kind = (kind or "sha256").lower().replace("-", "").replace("_", "")
    if kind in ("md5",):
        return hashlib.md5()
    if kind in ("sha1", "sha"):
        return hashlib.sha1()
    if kind in ("sha512",):
        return hashlib.sha512()
    if kind in ("sha256",):
        return hashlib.sha256()
    raise ValueError(f"unsupported checksum type: {kind!r}")


def file_checksum(path: str, kind: str = "sha256") -> str:
    h = _hasher(kind)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def validate_checksum_type(kind: str) -> str:
    """Raise ValueError for an unsupported hash name; return it unchanged."""
    _hasher(kind)
    return kind


def format_user_error(what: str, why: str, next_step: str) -> str:
    """Format a user-facing error with plain-language what / why / next-step lines."""
    lines = [f"Error: {what.strip()}"]
    if why and why.strip():
        lines.append(f"Why: {why.strip()}")
    if next_step and next_step.strip():
        lines.append(f"Next step: {next_step.strip()}")
    return "\n".join(lines)


def format_user_success(summary: str, *, detail: str = "") -> str:
    """Format an important user-facing confirmation line."""
    msg = summary.strip()
    if detail and detail.strip():
        return f"{msg} {detail.strip()}"
    return msg


def classify_error(err: str | BaseException | None) -> dict[str, str] | None:
    """Translate raw HTTP / socket / OS errors into plain-language diagnostics + actionable fix."""
    if err is None:
        return None
    raw = str(err).strip()
    if not raw:
        return None
    low = raw.lower()

    if "checksum mismatch" in low or "quarantined" in low:
        return {
            "code": "checksum_mismatch",
            "title": "Checksum Verification Failed",
            "explanation": "The downloaded file did not match the expected hash and was moved to quarantine for safety.",
            "next_step": "Re-download from the source or verify you entered the right expected checksum.",
            "action": "retry",
            "action_label": "Re-download",
        }
    if "captive portal" in low or "unexpected html" in low or "html page instead of" in low:
        return {
            "code": "captive_portal_html",
            "title": "Server Returned an HTML Page",
            "explanation": "Instead of the file, the server returned a web page (login screen, Wi-Fi captive portal, virus scan warning, or expired link). Your partial progress was protected.",
            "next_step": "Open the link in your browser to sign in or grab a fresh download URL, then click Update Link.",
            "action": "update_url",
            "action_label": "Update Link",
        }
    if any(k in low for k in ("http 401", "http 403", "http 410")):
        return {
            "code": "expired_link",
            "title": "Link Expired or Access Denied",
            "explanation": "The server rejected the download URL (temporary signed URL expired or authentication required). Existing partial data is preserved.",
            "next_step": "Generate a fresh download URL in your browser and update the link to resume from where you left off.",
            "action": "update_url",
            "action_label": "Update Link",
        }
    if "http 404" in low:
        return {
            "code": "not_found",
            "title": "File Not Found (HTTP 404)",
            "explanation": "The file no longer exists at this URL or the link was mistyped.",
            "next_step": "Verify the source page and update the download URL if the file moved.",
            "action": "update_url",
            "action_label": "Update Link",
        }
    if "http 407" in low or "proxy authentication" in low or "407 " in low:
        return {
            "code": "proxy_auth",
            "title": "Proxy Authentication Required (HTTP 407)",
            "explanation": "Your HTTP/SOCKS proxy requires a username and password.",
            "next_step": "Update Proxy settings with credentials (http://user:pass@host:port) or switch to Direct mode.",
            "action": "check_proxy",
            "action_label": "Open Settings",
        }
    if any(k in low for k in ("proxy", "socks5", "socks4", "connect proxy failed")):
        return {
            "code": "proxy_error",
            "title": "Proxy Connection Failed",
            "explanation": "OpenDL could not connect through the configured proxy server.",
            "next_step": "Verify your proxy/VPN app is running or switch Proxy Mode to Direct in Settings.",
            "action": "check_proxy",
            "action_label": "Check Proxy",
        }
    if any(k in low for k in ("http 429", "http 503", "too many requests", "service unavailable")):
        return {
            "code": "rate_limited",
            "title": "Server Rate-Limited Request",
            "explanation": "The server temporarily throttled connections due to high load or per-IP rate limits.",
            "next_step": "Wait a moment and retry, or lower Parallel Connections for this file.",
            "action": "retry",
            "action_label": "Retry",
        }
    if any(k in low for k in ("certificate_verify_failed", "ssl", "tlsv1", "handshake", "cert")):
        return {
            "code": "tls_error",
            "title": "TLS / SSL Certificate Error",
            "explanation": "Secure HTTPS verification failed (expired cert, corporate proxy, self-signed host, or wrong system clock).",
            "next_step": "Check your system clock, or add a per-domain rule allowing self-signed TLS if you trust this host.",
            "action": "check_tls",
            "action_label": "Domain Rules",
        }
    if any(k in low for k in ("enospc", "no space left", "insufficient disk space", "winerror 112", "winerror 39", "efbig", "file too large", "fat32")):
        return {
            "code": "disk_full",
            "title": "Disk Full or Filesystem Limit Reached",
            "explanation": "There is not enough free space on the target drive (or the drive is FAT32 with a 4 GiB max file size).",
            "next_step": "Free up disk space or move this download to an NTFS/APFS/ext4 drive with sufficient space.",
            "action": "free_disk",
            "action_label": "Retry After Freeing Space",
        }
    if any(k in low for k in ("winerror 206", "enametoolong", "file name too long", "filename_exced_range")):
        return {
            "code": "path_too_long",
            "title": "File Path Exceeds OS Limit",
            "explanation": "The destination directory plus filename exceeded the Windows MAX_PATH (260 character) limit.",
            "next_step": "Save to a shorter folder path or give the download a shorter filename.",
            "action": "retry",
            "action_label": "Retry",
        }
    if any(k in low for k in ("winerror 32", "winerror 33", "winerror 5", "permission denied", "permissionerror", "not writable", "sharing violation")):
        return {
            "code": "permission_lock",
            "title": "File Locked or Access Denied",
            "explanation": "Another program (often antivirus/Defender) locked the file, or the save folder is read-only.",
            "next_step": "Wait a few seconds for antivirus scanning to finish, or check folder write permissions and retry.",
            "action": "retry",
            "action_label": "Retry",
        }
    if any(k in low for k in ("ext-x-key", "encrypted hls", "aes-128")):
        return {
            "code": "hls_encrypted",
            "title": "Encrypted HLS Stream",
            "explanation": "This HLS playlist uses encryption keys that the native HLS engine cannot decrypt directly.",
            "next_step": "Install yt-dlp + ffmpeg and download this stream with the yt-dlp backend.",
            "action": "retry",
            "action_label": "Retry",
        }
    if any(k in low for k in ("getaddrinfo", "name or service not known", "nodename nor servname", "enetunreach", "ehostunreach", "network is unreachable", "waiting_network", "winerror 11001", "winerror 10051", "winerror 10065")):
        return {
            "code": "dns_offline",
            "title": "Network Offline or Host Unreachable",
            "explanation": "DNS resolution failed or the network disconnected (Wi-Fi switch, VPN reconnect, or laptop wake).",
            "next_step": "Check your internet/VPN connection and click Retry — all partial progress is safe.",
            "action": "retry",
            "action_label": "Retry",
        }
    if any(k in low for k in ("timed out", "timeout", "connectionreset", "remotedisconnected", "incompleteread", "stalled", "winerror 10054", "broken pipe")):
        return {
            "code": "timeout_stalled",
            "title": "Connection Dropped or Timed Out",
            "explanation": "The remote server closed the connection unexpectedly or stopped sending data.",
            "next_step": "Retry to resume automatically from the last saved byte.",
            "action": "retry",
            "action_label": "Retry",
        }
    return {
        "code": "transfer_error",
        "title": "Transfer Failed",
        "explanation": raw,
        "next_step": "Retry the transfer, or check the Events tab for detailed diagnostics.",
        "action": "retry",
        "action_label": "Retry",
    }
