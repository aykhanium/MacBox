# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import macbox
import prepare_runtime


class PrepareRuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.archive = self.root / "dxc.zip"

    def test_dxc_windows_archive_paths_are_normalized(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("bin\\x64\\dxc.exe", b"compiler")
            archive.writestr("LICENSE.txt", b"notice")
        output = self.root / "dxc"
        prepare_runtime.unpack_dxc(self.archive, output)
        self.assertEqual((output / "bin/x64/dxc.exe").read_bytes(), b"compiler")
        self.assertEqual((output / "LICENSE.txt").read_bytes(), b"notice")

    def test_dxc_archive_cannot_write_outside_the_destination(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("..\\unexpected.txt", b"wrong location")
        with self.assertRaisesRegex(RuntimeError, "Unexpected path"):
            prepare_runtime.unpack_dxc(self.archive, self.root / "dxc")
        self.assertFalse((self.root / "unexpected.txt").exists())

    def test_setup_rejects_mixing_disk_image_and_prepared_paths(self):
        with patch("macbox.platform.system", return_value="Darwin"), \
             patch("macbox.platform.machine", return_value="arm64"), \
             patch("macbox.ensure_engine") as ensure:
            with self.assertRaisesRegex(RuntimeError, "Use --gptk or"):
                macbox.main(["--home", str(self.root), "setup", "--gptk", "toolkit.dmg",
                             "--wine", "wine", "--toolchain", "toolchain", "--dxc", "dxc"])
        ensure.assert_not_called()

    def test_existing_runtime_skips_download_and_build(self):
        (self.root / "runtime").mkdir()
        with patch("prepare_runtime.validate_runtime", return_value=[]), \
             patch("prepare_runtime.download") as download:
            prepare_runtime.prepare_runtime(self.root, self.root / "engine", {}, self.root / "toolkit.dmg")
        download.assert_not_called()

    def test_download_rejects_wrong_digest_without_replacing_cached_file(self):
        cached = self.root / "artifact.zip"
        cached.write_bytes(b"old cache")

        def wrong_content(command, **kwargs):
            Path(command[command.index("--output") + 1]).write_bytes(b"unexpected download")

        with patch("prepare_runtime.subprocess.run", side_effect=wrong_content):
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                prepare_runtime.download(self.root, "https://example.invalid/artifact.zip", "0" * 64)
        self.assertEqual(cached.read_bytes(), b"old cache")
