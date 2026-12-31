#!/usr/bin/env python3
"""Exercise only disposable fixtures; never scan or delete live artifacts."""
import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import nginx_build_gc as gc


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="shellbento-gc ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.now = time.time()
        self.uid = os.geteuid()

    def file(self, name, days=120):
        path = self.root / name
        path.write_text("fixture")
        path.chmod(0o600)
        old = self.now - days * 86400
        os.utime(path, (old, old))
        return path

    def scan(self, kind, days=90, keep=3):
        fd = gc.open_directory(self.root)
        try:
            return gc.inventory(fd, kind, days, keep, self.now, self.uid)
        finally:
            os.close(fd)

    def test_each_backup_class_has_its_own_floor(self):
        for suffix in (".bin", ".conf", "_config.tar.gz"):
            for i in range(5):
                self.file(f"nginx_20260101_00000{i}{suffix}", days=130-i)
        manifest = self.file("manifest_20260101_000000.txt")
        service = self.file("nginx_20260101_000000.service")
        records = self.scan("backup")
        self.assertEqual(len(records), 6)
        for suffix in (".bin", ".conf", "_config.tar.gz"):
            self.assertEqual({name for name, _, _ in records if name.endswith(suffix)}, {
                f"nginx_20260101_000000{suffix}", f"nginx_20260101_000001{suffix}"})
        self.assertTrue(manifest.exists() and service.exists())

    def test_not_old_enough_even_above_keep_floor(self):
        for i in range(5):
            self.file(f"nginx_20260101_00000{i}.bin", days=10-i)
        self.assertEqual(self.scan("backup"), [])

    def test_safe_names_and_no_symlinks_or_hardlinks(self):
        target = self.file("external fixture")
        alias = self.root / "nginx_install_20260101_000000.log"
        alias.symlink_to(target)
        link = self.root / "nginx_install_20260101_000001.log"
        os.link(target, link)
        self.file("nginx_install_../../unrelated.log".replace("/", "_"))
        unsafe = self.file("nginx_install_20260101_000002.log")
        unsafe.chmod(0o666)
        valid = self.file("nginx_install_20260101_000003.log")
        self.assertEqual([name for name, _, _ in self.scan("log", days=30)], [valid.name])
        self.assertTrue(target.exists() and alias.is_symlink() and link.exists())

    def test_build_directory_is_report_only(self):
        path = self.root / "nginx-build.Ab1Cd2"
        path.mkdir()
        old = self.now - 5 * 86400
        os.utime(path, (old, old))
        other = self.root / "nginx-build.not-generated"
        other.mkdir()
        os.utime(other, (old, old))
        records = self.scan("build", days=1)
        self.assertEqual([r[0] for r in records], [path.name])
        fd = gc.open_directory(self.root)
        try:
            with self.assertRaises(ValueError):
                gc.unlink_candidate(fd, records[0][0], records[0][1], self.uid)
        finally:
            os.close(fd)
        self.assertTrue(path.is_dir() and other.is_dir())

    def test_file_identity_change_refuses_then_exact_fixture_can_unlink(self):
        path = self.file("nginx_install_20260101_000000.log")
        original = self.scan("log", days=30)[0][1]
        path.write_text("modified")
        fd = gc.open_directory(self.root)
        try:
            with self.assertRaises(ValueError):
                gc.unlink_candidate(fd, path.name, original, self.uid)
            self.assertTrue(path.exists())
            info = os.stat(path)
            gc.unlink_candidate(fd, path.name, info, self.uid)
            self.assertFalse(path.exists())
        finally:
            os.close(fd)

    def test_root_symlink_and_relative_path_refused(self):
        directory = self.root / "fixture"
        directory.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(directory, target_is_directory=True)
        with self.assertRaises(OSError):
            gc.open_directory(alias)
        with self.assertRaises(ValueError):
            gc.open_directory("relative")
        with self.assertRaises(ValueError):
            gc.open_directory("/")

    def test_retention_is_bounded(self):
        for value in ("0", "2", "-1", "3*1", "999999999999999"):
            with patch.dict(os.environ, {"NGINX_GC_BACKUP_KEEP": value}):
                with self.assertRaises(ValueError):
                    gc.bounded_env("NGINX_GC_BACKUP_KEEP", 3, low=3, high=10000)

    @unittest.skipUnless(sys.platform == "linux", "Linux-only CLI")
    def test_main_default_preview_and_legacy_alias_are_nonmutating(self):
        path = self.file("nginx_install_20260101_000000.log")
        with patch.dict(os.environ, {"NGINX_GC_BUILD_ROOT": str(self.root)}), \
                patch.object(gc, "LOG_DIR", self.root), \
                patch.object(gc, "BACKUP_DIR", self.root), \
                patch.object(gc, "inventory", wraps=lambda fd, kind, days, keep, now, uid:
                             actual_inventory(fd, kind, days, keep, now, self.uid)):
            for options in ([], ["--dry-run"], ["--plan"]):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(gc.main(options), 0)
                self.assertIn("CANDIDATE", output.getvalue())
                self.assertTrue(path.exists())

    @unittest.skipUnless(sys.platform == "linux", "Linux-only CLI")
    def test_noninteractive_apply_refused_before_scan(self):
        with patch.object(gc.os, "geteuid", return_value=0), \
                patch.object(gc.sys.stdin, "isatty", return_value=False), \
                patch.object(gc, "open_directory") as opened, \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as result:
                gc.main(["--apply"])
            self.assertEqual(result.exception.code, 2)
            opened.assert_not_called()


actual_inventory = gc.inventory
if __name__ == "__main__":
    unittest.main()
