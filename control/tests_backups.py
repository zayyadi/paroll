"""Unit tests for encrypted backups, manifests and restore guards.

These do not need a Postgres server. The end-to-end version (dump, restore,
drill, audit) lives in ``control/tests_integration.py``.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from company.models import Company
from control.backups import files
from control.backups.crypto import (
    BackupFormatError,
    decrypt_file,
    encrypt_file,
)
from control.backups.dump import BackupError, dump_tenant
from control.backups.manifest import (
    ManifestError,
    read_manifest,
    verify_cipher_file,
)
from control.backups.restore import RestoreError, restore_into, restore_tenant
from control.models import Tenant, TenantState

KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="  # 32 zero bytes, urlsafe


class CryptoBackupTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = os.path.join(self.tmp.name, "plain.dump")
        self.dst = os.path.join(self.tmp.name, "cipher.enc")

    def _write(self, payload: bytes = b"hello tenant"):
        with open(self.src, "wb") as handle:
            handle.write(payload)

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_roundtrip(self):
        payload = os.urandom(1024 * 1024 * 2 + 17)  # exercises multiple chunks
        self._write(payload)
        plain_bytes, cipher_bytes, digest = encrypt_file(
            self.src, self.dst, tenant_slug="acme"
        )
        self.assertEqual(plain_bytes, len(payload))
        self.assertGreater(cipher_bytes, plain_bytes)
        self.assertNotIn(b"hello", open(self.dst, "rb").read()[:64])

        out = os.path.join(self.tmp.name, "out.dump")
        written = decrypt_file(self.dst, out, expected_slug="acme")
        self.assertEqual(written, len(payload))
        with open(out, "rb") as handle:
            self.assertEqual(handle.read(), payload)

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_wrong_tenant_rejected(self):
        self._write()
        encrypt_file(self.src, self.dst, tenant_slug="acme")
        with self.assertRaises(BackupFormatError):
            decrypt_file(self.dst, os.path.join(self.tmp.name, "x"), expected_slug="bravo")

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_tampered_ciphertext_rejected(self):
        self._write(b"x" * 100)
        encrypt_file(self.src, self.dst, tenant_slug="acme")
        data = bytearray(open(self.dst, "rb").read())
        data[-17] ^= 0xFF
        with open(self.dst, "wb") as handle:
            handle.write(data)
        with self.assertRaises(BackupFormatError):
            decrypt_file(self.dst, os.path.join(self.tmp.name, "x"), expected_slug="acme")

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_truncated_rejected(self):
        self._write(b"y" * 50)
        encrypt_file(self.src, self.dst, tenant_slug="acme")
        data = open(self.dst, "rb").read()
        with open(self.dst, "wb") as handle:
            handle.write(data[:-3])
        with self.assertRaises(BackupFormatError):
            decrypt_file(self.dst, os.path.join(self.tmp.name, "x"), expected_slug="acme")


class ManifestTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cipher = os.path.join(self.tmp.name, "b.dump.enc")
        self.manifest = os.path.join(self.tmp.name, "b.manifest.json")
        with open(self.cipher, "wb") as handle:
            handle.write(b"cipher-bytes")

    def _build(self):
        from control.backups.manifest import build_manifest, write_manifest
        from control.backups.crypto import backup_key

        import hashlib

        payload = build_manifest(
            tenant_slug="acme",
            database="t_acme",
            cipher_path=self.cipher,
            plain_bytes=10,
            cipher_bytes=12,
            cipher_sha256=hashlib.sha256(b"cipher-bytes").hexdigest(),
        )
        write_manifest(self.manifest, payload)
        return payload

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_verify_ok(self):
        self._build()
        payload, path = verify_cipher_file(self.manifest, expected_tenant="acme")
        self.assertEqual(payload["database"], "t_acme")
        self.assertEqual(path, self.cipher)

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_edited_manifest_rejected(self):
        self._build()
        data = json.load(open(self.manifest))
        data["tenant"] = "bravo"
        json.dump(data, open(self.manifest, "w"))
        with self.assertRaises(ManifestError):
            read_manifest(self.manifest, expected_tenant="bravo")

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_wrong_tenant_rejected(self):
        self._build()
        with self.assertRaises(ManifestError):
            read_manifest(self.manifest, expected_tenant="bravo")

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_changed_cipher_rejected(self):
        self._build()
        with open(self.cipher, "wb") as handle:
            handle.write(b"different")
        with self.assertRaises(ManifestError):
            verify_cipher_file(self.manifest, expected_tenant="acme")


class DumpAndRetentionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        company = Company.objects.create(name="Backup Co")
        self.tenant = Tenant.objects.create(
            company=company,
            slug="backup-co",
            db_name="t_backup",
            db_user="r_backup",
            owner_email="owner@backup.ng",
            state=TenantState.READY,
        )
        self.tenant.set_database_password("pw")

    def _fake_dump(self, tenant, destination):
        with open(destination, "wb") as handle:
            handle.write(b"PGDMP fake custom dump" * 100)

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY, TENANT_BACKUP_DIR="")
    def test_dump_creates_encrypted_file_and_manifest(self):
        with override_settings(TENANT_BACKUP_DIR=self.tmp.name):
            with patch(
                "control.backups.dump.run_pg_dump", side_effect=self._fake_dump
            ):
                manifest = dump_tenant(self.tenant, stamp="20260101T000000Z")

            self.assertTrue(os.path.exists(manifest["cipher_path"]))
            self.assertTrue(os.path.exists(manifest["manifest_path"]))
            payload, cipher_path = verify_cipher_file(
                manifest["manifest_path"], expected_tenant="backup-co"
            )
            self.assertEqual(payload["database"], "t_backup")

            out = os.path.join(self.tmp.name, "restored.dump")
            decrypt_file(cipher_path, out, expected_slug="backup-co")
            self.assertIn(b"PGDMP", open(out, "rb").read())

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_dump_failure_is_wrapped(self):
        with override_settings(TENANT_BACKUP_DIR=self.tmp.name):
            with patch(
                "control.backups.dump.run_pg_dump",
                side_effect=BackupError("pg_dump is not installed on this host"),
            ):
                with self.assertRaises(BackupError):
                    dump_tenant(self.tenant)

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_retention_removes_only_old_pairs(self):
        with override_settings(TENANT_BACKUP_DIR=self.tmp.name):
            with patch(
                "control.backups.dump.run_pg_dump", side_effect=self._fake_dump
            ):
                old = dump_tenant(self.tenant, stamp="20240101T000000Z")
                new = dump_tenant(self.tenant, stamp="20260101T000000Z")

            old_time = (timezone.now() - timedelta(days=90)).timestamp()
            for path in (old["cipher_path"], old["manifest_path"]):
                os.utime(path, (old_time, old_time))

            removed = files.prune("backup-co", keep_days=14)
            self.assertEqual(removed, 1)
            self.assertFalse(os.path.exists(old["manifest_path"]))
            self.assertTrue(os.path.exists(new["manifest_path"]))

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_restore_requires_confirmation(self):
        with override_settings(TENANT_BACKUP_DIR=self.tmp.name):
            with self.assertRaises(RestoreError):
                restore_tenant(self.tenant, confirm=False)

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY)
    def test_restore_refuses_foreign_database(self):
        with override_settings(TENANT_BACKUP_DIR=self.tmp.name):
            with patch(
                "control.backups.dump.run_pg_dump", side_effect=self._fake_dump
            ):
                manifest = dump_tenant(self.tenant, stamp="20260101T000000Z")
            with self.assertRaises(RestoreError):
                restore_into(
                    self.tenant,
                    manifest["manifest_path"],
                    "someone_elses_db",
                    drop_existing=True,
                )
