"""Adversarial tests for pure-stdlib credential encryption, key handling, migration, and backup/restore."""
from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from opendl.core.secrets import ENC_PREFIX, SecretBox, is_encrypted
from opendl.core.store import Store


def _flip_byte(token: str, index_from_start: int) -> str:
    assert token.startswith(ENC_PREFIX)
    raw = bytearray(base64.urlsafe_b64decode(token[len(ENC_PREFIX):].encode("ascii")))
    raw[index_from_start] ^= 0x01
    return ENC_PREFIX + base64.urlsafe_b64encode(bytes(raw)).decode("ascii")


class TestCryptoAdversarial(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-crypto-adv-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # Ensure ambient env does not interfere unless explicitly set by a test
        self._orig_env = os.environ.pop("OPENDL_MASTER_KEY", None)

    def tearDown(self):
        if self._orig_env is not None:
            os.environ["OPENDL_MASTER_KEY"] = self._orig_env
        else:
            os.environ.pop("OPENDL_MASTER_KEY", None)

    def test_tampered_ciphertext_mac_nonce_and_truncation_are_rejected(self):
        box = SecretBox(b"K" * 32)
        tok = box.encrypt_str("super-secret-password-9876", aad="domain_auth:example.com:password")
        self.assertTrue(is_encrypted(tok))
        self.assertEqual(
            box.decrypt_str(tok, aad="domain_auth:example.com:password"),
            "super-secret-password-9876",
        )

        # 1. Flip a bit in the nonce (byte 0..15)
        with self.assertRaises(ValueError):
            box.decrypt_str(_flip_byte(tok, 0), aad="domain_auth:example.com:password")

        # 2. Flip a bit in the ciphertext (byte 16..-33)
        with self.assertRaises(ValueError):
            box.decrypt_str(_flip_byte(tok, 18), aad="domain_auth:example.com:password")

        # 3. Flip a bit in the HMAC tag (last 32 bytes)
        with self.assertRaises(ValueError):
            box.decrypt_str(_flip_byte(tok, -1), aad="domain_auth:example.com:password")

        # 4. Truncated / malformed payloads
        for bad in (
            ENC_PREFIX,
            ENC_PREFIX + "AAAA",
            ENC_PREFIX + "!!!not-base64!!!",
            ENC_PREFIX + base64.urlsafe_b64encode(b"short" * 4).decode("ascii"),
        ):
            with self.assertRaises(ValueError):
                box.decrypt_str(bad, aad="domain_auth:example.com:password")

    def test_aad_domain_and_field_swap_rejected(self):
        box = SecretBox(b"M" * 32)
        tok = box.encrypt_str("secret-cookie", aad="domain_auth:a.example:cookie")
        # Swapping domain or field or omitting AAD must fail authentication
        for wrong_aad in (
            "",
            "domain_auth:b.example:cookie",
            "domain_auth:a.example:password",
            "setting:proxy_url",
        ):
            with self.assertRaises(ValueError):
                box.decrypt_str(tok, aad=wrong_aad)

    def test_corrupted_key_file_raises_and_is_not_silently_overwritten(self):
        db_path = os.path.join(self.tmp, "state.db")
        key_path = os.path.join(self.tmp, ".opendl.key")
        corrupt_contents = "dpapi:v1:corrupted-or-other-user-blob\n"
        with open(key_path, "w", encoding="utf-8") as f:
            f.write(corrupt_contents)

        with self.assertRaises(ValueError):
            SecretBox.for_db(db_path)

        # Crucially, the existing .opendl.key file MUST NOT be silently clobbered!
        with open(key_path, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), corrupt_contents)

    def test_missing_key_file_does_not_destroy_encrypted_db_and_restore_recovers(self):
        db_path = os.path.join(self.tmp, "opendl.db")
        key_path = os.path.join(self.tmp, ".opendl.key")

        st1 = Store(db_path)
        st1.set_setting("domain_auth", {"vault.local": {"username": "u1", "password": "VaultPassword#1"}})
        st1.set_setting("proxy_url", "http://alice:ProxySecret#2@proxy.local:8080")
        st1.close()
        self.assertTrue(os.path.isfile(key_path))

        # Move key away (simulate missing key file while encrypted DB remains)
        backup_key = os.path.join(self.tmp, "saved.key")
        shutil.move(key_path, backup_key)

        # Opening DB without the original key cannot decrypt existing secrets
        st2 = Store(db_path)
        self.assertEqual(st2.get_setting("domain_auth", {}), {})
        self.assertEqual(st2.get_setting("proxy_url", ""), "")
        st2.close()

        # Restoring the original key recovers ALL original credentials intact (DB wasn't corrupted!)
        shutil.copy2(backup_key, key_path)
        st3 = Store(db_path)
        da = st3.get_setting("domain_auth", {})
        self.assertEqual(da["vault.local"]["password"], "VaultPassword#1")
        self.assertEqual(st3.get_setting("proxy_url", ""), "http://alice:ProxySecret#2@proxy.local:8080")
        st3.close()

    def test_legacy_plaintext_migration_and_halfway_interrupted_recovery(self):
        db_path = os.path.join(self.tmp, "legacy.db")
        # Create a legacy unencrypted DB directly via sqlite3 (no OpenDL Store yet)
        con = sqlite3.connect(db_path)
        con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
        legacy_auth = {
            "a.example": {"username": "u1", "password": "PlainPassA", "cookie": "sid=A1"},
            "b.example": {"username": "u2", "password": "PlainPassB", "headers": {"Authorization": "Bearer TokB"}},
        }
        legacy_proxy = "http://user:PlainProxyPass@proxy.example:3128"
        con.execute("INSERT INTO settings(key, value) VALUES (?, ?)", ("domain_auth", json.dumps(legacy_auth)))
        con.execute("INSERT INTO settings(key, value) VALUES (?, ?)", ("proxy_url", json.dumps(legacy_proxy)))
        con.commit()
        con.close()

        # Simulate a halfway crash during migration (domain_auth encrypted, crash before proxy_url)
        orig_enc = Store._encrypt_setting_value
        calls = [0]

        def flaky_enc(self_s, key, val):
            calls[0] += 1
            if key == "proxy_url" and calls[0] == 2:
                raise RuntimeError("simulated power loss mid-migration")
            return orig_enc(self_s, key, val)

        with mock.patch.object(Store, "_encrypt_setting_value", flaky_enc):
            with self.assertRaises(RuntimeError):
                Store(db_path)

        # Now reopen normally: migration must finish cleanly with zero data loss and no double-encryption!
        st = Store(db_path)
        da = st.get_setting("domain_auth", {})
        px = st.get_setting("proxy_url", "")
        st.close()

        self.assertEqual(da["a.example"]["password"], "PlainPassA")
        self.assertEqual(da["a.example"]["cookie"], "sid=A1")
        self.assertEqual(da["b.example"]["password"], "PlainPassB")
        self.assertEqual(da["b.example"]["headers"]["Authorization"], "Bearer TokB")
        self.assertEqual(px, legacy_proxy)

        # Verify raw DB file on disk contains NO plaintext secrets after migration + scrub
        raw_bytes = open(db_path, "rb").read()
        for secret in (b"PlainPassA", b"PlainPassB", b"TokB", b"PlainProxyPass"):
            self.assertNotIn(secret, raw_bytes)

        # Also simulate an externally half-migrated DB where 1 domain is already enc:v1: and 1 is plaintext
        box = SecretBox.for_db(db_path)
        con2 = sqlite3.connect(db_path)
        half = {
            "a.example": {"username": "u1", "password": box.encrypt_str("KeepEncA", aad="domain_auth:a.example:password")},
            "c.example": {"username": "u3", "password": "StillPlainC"},
        }
        con2.execute("UPDATE settings SET value=? WHERE key='domain_auth'", (json.dumps(half),))
        con2.commit()
        con2.close()

        st2 = Store(db_path)
        da2 = st2.get_setting("domain_auth", {})
        st2.close()
        self.assertEqual(da2["a.example"]["password"], "KeepEncA")
        self.assertEqual(da2["c.example"]["password"], "StillPlainC")
        self.assertNotIn(b"StillPlainC", open(db_path, "rb").read())

    def test_backup_and_restore_same_user_and_portable_master_key(self):
        # 1. State-directory backup/restore (opendl.db + .opendl.key)
        dir_a = os.path.join(self.tmp, "dir_a")
        dir_b = os.path.join(self.tmp, "dir_b")
        os.makedirs(dir_a, exist_ok=True)
        os.makedirs(dir_b, exist_ok=True)

        st_a = Store(os.path.join(dir_a, "opendl.db"))
        st_a.set_setting("domain_auth", {"corp.example": {"username": "dan", "password": "BackupSecret#42"}})
        st_a.set_setting("proxy_url", "socks5://dan:Proxy42@127.0.0.1:1080")
        st_a.close()

        shutil.copy2(os.path.join(dir_a, "opendl.db"), os.path.join(dir_b, "opendl.db"))
        shutil.copy2(os.path.join(dir_a, ".opendl.key"), os.path.join(dir_b, ".opendl.key"))

        st_b = Store(os.path.join(dir_b, "opendl.db"))
        self.assertEqual(st_b.get_setting("domain_auth")["corp.example"]["password"], "BackupSecret#42")
        self.assertEqual(st_b.get_setting("proxy_url"), "socks5://dan:Proxy42@127.0.0.1:1080")
        st_b.close()

        # 2. Cross-machine portable backup using OPENDL_MASTER_KEY (without .opendl.key)
        dir_c = os.path.join(self.tmp, "dir_c")
        dir_d = os.path.join(self.tmp, "dir_d")
        os.makedirs(dir_c, exist_ok=True)
        os.makedirs(dir_d, exist_ok=True)
        os.environ["OPENDL_MASTER_KEY"] = "portable-operator-secret-key-999"

        st_c = Store(os.path.join(dir_c, "opendl.db"))
        st_c.set_setting("domain_auth", {"cloud.example": {"username": "ops", "password": "PortableSecret#77"}})
        st_c.close()

        shutil.copy2(os.path.join(dir_c, "opendl.db"), os.path.join(dir_d, "opendl.db"))
        # Wrong master key fails cleanly
        os.environ["OPENDL_MASTER_KEY"] = "wrong-operator-key"
        st_wrong = Store(os.path.join(dir_d, "opendl.db"))
        self.assertEqual(st_wrong.get_setting("domain_auth", {}), {})
        st_wrong.close()

        # Correct master key restores cleanly
        os.environ["OPENDL_MASTER_KEY"] = "portable-operator-secret-key-999"
        st_d = Store(os.path.join(dir_d, "opendl.db"))
        self.assertEqual(st_d.get_setting("domain_auth")["cloud.example"]["password"], "PortableSecret#77")
        st_d.close()


if __name__ == "__main__":
    unittest.main()
