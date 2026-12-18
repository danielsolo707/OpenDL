"""Zero-dependency authenticated encryption for stored credentials at rest.

Threat model:
- Protects credentials (domain passwords, cookies, credential-bearing proxy URLs)
  stored in SQLite against casual DB inspection, shared/copied `.db` files, backups,
  accidental commits, and cross-user local reads.
- Uses pure-stdlib HKDF-SHA256 + HMAC-SHA256-CTR + Encrypt-then-HMAC-SHA256
  (128-bit random nonce, domain/field AAD binding, format `enc:v1:<b64url>`).
- Master key protection:
  * Optional `OPENDL_MASTER_KEY` environment override (deterministic/operator-managed).
  * Windows: 32-byte random master key wrapped via Windows DPAPI (`CryptProtectData`,
    user-scoped, `CRYPTPROTECT_UI_FORBIDDEN`) and stored in owner-ACL `.opendl.key`.
  * macOS/Linux: OS keyring (`security` / `secret-tool`) when active for the default
    state directory, else owner-only (`0600`) `.opendl.key` inside a `0700` directory.
- Residual risk: does not defend against live code execution running as the same OS user.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import shutil
import struct
import subprocess
import sys
from typing import Optional, TypeGuard

from .fsutil import secure_dir_permissions, write_secret_file

ENC_PREFIX = "enc:v1:"
_KEY_FILENAME = ".opendl.key"
_DPAPI_PREFIX = "dpapi:v1:"
_RAW_PREFIX = "raw:v1:"
_KEYRING_SERVICE = "opendl-credential-key"


class SecretKeyError(ValueError):
    """Raised when an existing credential master key file cannot be read or unwrapped."""


def is_encrypted(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and value.startswith(ENC_PREFIX)


def _hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out = bytearray()
    block = b""
    counter = 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def _ctr_keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(enc_key, nonce + struct.pack(">Q", counter), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def _xor_bytes(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


# ---------- Windows DPAPI ----------
def _dpapi_protect(data: bytes) -> Optional[bytes]:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return None
        crypt32 = windll.crypt32
        kernel32 = windll.kernel32
        buf = ctypes.create_string_buffer(data, len(data))
        in_blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        # CRYPTPROTECT_UI_FORBIDDEN = 0x1
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob), "OpenDL", None, None, None, 0x01, ctypes.byref(out_blob)
        )
        if not ok:
            return None
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return None


def _dpapi_unprotect(data: bytes) -> Optional[bytes]:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return None
        crypt32 = windll.crypt32
        kernel32 = windll.kernel32
        buf = ctypes.create_string_buffer(data, len(data))
        in_blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
        )
        if not ok:
            return None
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return None


# ---------- POSIX / macOS optional OS keyring ----------
def _keyring_account_for(db_dir: str) -> str:
    return hashlib.sha256(os.path.normcase(os.path.abspath(db_dir)).encode("utf-8")).hexdigest()[:24]


def _keyring_get(account: str) -> Optional[bytes]:
    try:
        if sys.platform == "darwin" and shutil.which("security"):
            res = subprocess.run(
                ["security", "find-generic-password", "-s", _KEYRING_SERVICE, "-a", account, "-w"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return base64.urlsafe_b64decode(res.stdout.strip().encode("ascii"))
        elif os.name == "posix" and os.environ.get("DBUS_SESSION_BUS_ADDRESS") and shutil.which("secret-tool"):
            res = subprocess.run(
                ["secret-tool", "lookup", "service", _KEYRING_SERVICE, "account", account],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return base64.urlsafe_b64decode(res.stdout.strip().encode("ascii"))
    except Exception:
        pass
    return None


def _keyring_set(account: str, raw_key: bytes) -> bool:
    b64 = base64.urlsafe_b64encode(raw_key).decode("ascii")
    try:
        if sys.platform == "darwin" and shutil.which("security"):
            # Pass key via stdin/security -i? macOS `security add-generic-password -w` takes argv;
            # avoid putting secret in argv on macOS -> skip CLI keyring and use 0600 keyfile instead.
            return False
        if os.name == "posix" and os.environ.get("DBUS_SESSION_BUS_ADDRESS") and shutil.which("secret-tool"):
            res = subprocess.run(
                ["secret-tool", "store", "--label=OpenDL Credential Key", "service", _KEYRING_SERVICE, "account", account],
                input=b64, capture_output=True, text=True, timeout=5, check=False,
            )
            return res.returncode == 0
    except Exception:
        pass
    return False


def _key_from_env() -> Optional[bytes]:
    raw = (os.environ.get("OPENDL_MASTER_KEY") or "").strip()
    if not raw:
        return None
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _load_or_create_key(db_path: str) -> bytes:
    env_key = _key_from_env()
    if env_key is not None:
        return env_key
    if not db_path or db_path == ":memory:" or db_path.startswith("file::memory:"):
        return secrets.token_bytes(32)

    db_dir = os.path.dirname(os.path.abspath(db_path)) or "."
    os.makedirs(db_dir, mode=0o700, exist_ok=True)
    secure_dir_permissions(db_dir)
    key_file = os.path.join(db_dir, _KEY_FILENAME)

    if os.path.isfile(key_file):
        try:
            with open(key_file, encoding="utf-8") as f:
                text = f.read().strip()
            if text.startswith(_DPAPI_PREFIX):
                blob = base64.urlsafe_b64decode(text[len(_DPAPI_PREFIX):].encode("ascii"))
                unwrapped = _dpapi_unprotect(blob)
                if unwrapped and len(unwrapped) == 32:
                    return unwrapped
                raise SecretKeyError(
                    f"failed to unwrap DPAPI master key from {key_file}; "
                    "restore the original Windows user profile or set OPENDL_MASTER_KEY"
                )
            if text.startswith(_RAW_PREFIX):
                raw = base64.urlsafe_b64decode(text[len(_RAW_PREFIX):].encode("ascii"))
                if len(raw) == 32:
                    return raw
                raise SecretKeyError(f"invalid raw master key length in {key_file}")
            if text.startswith("keyring:v1:"):
                account = text[len("keyring:v1:"):].strip()
                k = _keyring_get(account)
                if k and len(k) == 32:
                    return k
                raise SecretKeyError(
                    f"OS keyring entry for {key_file} is unavailable; unlock the keyring or set OPENDL_MASTER_KEY"
                )
            raise SecretKeyError(f"unrecognized master key format in {key_file}")
        except SecretKeyError:
            raise
        except Exception as exc:
            raise SecretKeyError(f"failed to load master key from {key_file}: {exc}") from exc

    # Generate new 32-byte random master key and persist securely.
    new_key = secrets.token_bytes(32)
    if os.name == "nt":
        wrapped = _dpapi_protect(new_key)
        if wrapped:
            write_secret_file(key_file, _DPAPI_PREFIX + base64.urlsafe_b64encode(wrapped).decode("ascii") + "\n")
            return new_key
    else:
        account = _keyring_account_for(db_dir)
        if _keyring_set(account, new_key):
            write_secret_file(key_file, f"keyring:v1:{account}\n")
            return new_key

    write_secret_file(key_file, _RAW_PREFIX + base64.urlsafe_b64encode(new_key).decode("ascii") + "\n")
    return new_key


class SecretBox:
    """Authenticated symmetric encryption box bound to a SQLite database."""

    def __init__(self, master_key: bytes):
        if len(master_key) < 16:
            raise ValueError("master key too short")
        self._key = bytes(master_key)

    @classmethod
    def for_db(cls, db_path: str) -> "SecretBox":
        return cls(_load_or_create_key(db_path))

    def encrypt_str(self, plaintext: str, *, aad: str = "") -> str:
        if not plaintext:
            return ""
        if is_encrypted(plaintext):
            return plaintext
        nonce = secrets.token_bytes(16)
        keys = _hkdf_sha256(self._key, nonce, b"opendl-enc-v1", 64)
        enc_key, mac_key = keys[:32], keys[32:]
        pt = plaintext.encode("utf-8")
        ct = _xor_bytes(pt, _ctr_keystream(enc_key, nonce, len(pt)))
        aad_b = aad.encode("utf-8")
        mac = hmac.new(mac_key, b"v1|" + aad_b + b"|" + nonce + ct, hashlib.sha256).digest()
        token = base64.urlsafe_b64encode(nonce + ct + mac).decode("ascii")
        return ENC_PREFIX + token

    def decrypt_str(self, value: str, *, aad: str = "") -> str:
        if not value or not isinstance(value, str):
            return ""
        if not is_encrypted(value):
            return value
        raw = base64.urlsafe_b64decode(value[len(ENC_PREFIX):].encode("ascii"))
        if len(raw) < 16 + 32:
            raise ValueError("corrupted encrypted secret")
        nonce = raw[:16]
        mac = raw[-32:]
        ct = raw[16:-32]
        keys = _hkdf_sha256(self._key, nonce, b"opendl-enc-v1", 64)
        enc_key, mac_key = keys[:32], keys[32:]
        aad_b = aad.encode("utf-8")
        expected = hmac.new(mac_key, b"v1|" + aad_b + b"|" + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, expected):
            raise ValueError("secret authentication tag mismatch")
        pt = _xor_bytes(ct, _ctr_keystream(enc_key, nonce, len(ct)))
        return pt.decode("utf-8")
