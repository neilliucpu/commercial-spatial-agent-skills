"""Regression tests for release checks and installation recovery."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import install_skills as installer
import validate_repo as validator


class DistributionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dest = Path(temp.name) / "skills"
        self.names = installer.resolve_skills(installer.load_catalog(), "core", None)
        stream = contextlib.redirect_stdout(io.StringIO())
        stream.__enter__()
        self.addCleanup(stream.__exit__, None, None, None)

    def install(self, force=False, preview=False):
        installer.install_skills(self.names, self.dest, force, preview)

    def test_preview_does_not_create_target(self):
        self.install(preview=True)
        self.assertFalse(self.dest.exists())

    def test_invalid_last_item_cannot_leave_partial_installation(self):
        self.names.append("../outside")
        with self.assertRaises(SystemExit):
            self.install()
        self.assertFalse(self.dest.exists())

    def test_reject_source_as_target(self):
        self.dest = installer.SKILLS_DIR
        with self.assertRaises(SystemExit):
            self.install(force=True, preview=True)

    def test_linked_skill_is_skipped_and_never_replaced(self):
        self.names = self.names[:1]
        # Match the installer's canonical parent even if TEMP uses a short path or junction.
        linked = self.dest.resolve() / self.names[0]
        original = Path.is_symlink

        def is_link(path):
            return path == linked or original(path)

        with patch.object(Path, "is_symlink", is_link):
            self.install(preview=True)
            self.install()
            self.assertFalse(self.dest.exists())
            with self.assertRaises(SystemExit):
                self.install(force=True)

    def test_force_keeps_originals(self):
        self.install()
        marker = self.dest / self.names[0] / "local.txt"
        marker.write_text("draft", encoding="utf8")
        self.install(force=True)
        backup, = self.dest.glob(".skill-backup-*")
        self.assertEqual((backup / self.names[0] / marker.name).read_text(), "draft")
        self.assertFalse(marker.exists())

    def test_copy_failure_preserves_existing_files(self):
        self.install()
        marker = self.dest / self.names[0] / "custom"
        marker.touch()
        with patch.object(installer.shutil, "copytree", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.install(force=True)
        self.assertTrue(marker.exists())
        self.assertFalse(list(self.dest.glob(".skill-stage-*")))

    def test_swap_failure_rolls_back_previous_skills(self):
        self.install()
        for name in self.names:
            (self.dest / name / "custom").touch()
        original = Path.rename

        def fail_second(src, dst):
            if src.parent.name.startswith(".skill-stage-") and src.name == self.names[1]:
                raise PermissionError("locked")
            return original(src, dst)

        with patch.object(Path, "rename", fail_second):
            with self.assertRaises(PermissionError):
                self.install(force=True)
        for name in self.names:
            self.assertTrue((self.dest / name / "custom").exists())
        self.assertFalse(list(self.dest.glob(".skill-stage-*")))

    def test_link_boundaries(self):
        md = ROOT / "README.md"
        self.assertFalse(validator.check_links(md, "[ok](LICENSE)"))
        self.assertEqual(len(validator.check_links(md, "[a](../) [b](missing.md)")), 2)

    def test_secret_screening(self):
        for value in ("ghp_" + "x" * 32, "dev" + "@example.org", "-----BEGIN " + "PRIVATE KEY-----"):
            self.assertTrue(any(pattern.search(value) for _, pattern in validator.FORBIDDEN_PATTERNS))


if __name__ == "__main__":
    unittest.main()
