import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import storage
from storage import Packet, Store, Upload, string, u32


def block(data=b"payload", offset=0):
    return Packet(offset.to_bytes(8, "big") + string(data))


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "storage"
        self.root.mkdir()
        self.store = Store(self.root)
        self.addCleanup(self.store.close)

    def test_outside_and_unknown_names(self):
        for name in (b"../x.tar", b"/home/x.tar", b"/backup/../x.tar",
                     b"x/y.tar", b".incoming", b"key", b"x\0.tar", b"x\\y.tar"):
            with self.subTest(name=name), self.assertRaises(PermissionError):
                storage.filename(name)

    def test_links(self):
        outside = self.base / "private"
        outside.write_bytes(b"secret")
        (self.root / "link.tar").symlink_to(outside)
        os.link(outside, self.root / "hard.tar")
        self.assertEqual(self.store.listing(), [])
        for name in (b"link.tar", b"hard.tar"):
            with self.assertRaises(PermissionError):
                self.store.request(3, Packet(string(name) + u32(1)))
            with self.assertRaises(FileExistsError):
                upload = Upload(self.store, name)
                upload.write(block())
                upload.commit()
        self.assertEqual(outside.read_bytes(), b"secret")

    def test_disconnect(self):
        other = Store(self.root)
        key = other.request(3, Packet(string(b"x.tar") + u32(26)))[1:]
        other.request(6, Packet(key + block().data))
        self.assertEqual(self.store.listing(), [])
        other.close()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_stale_and_concurrent(self):
        (self.root / ".incoming").write_bytes(b"old")
        upload = Upload(self.store, b"x.tar")
        upload.write(block())
        with self.assertRaises(BlockingIOError):
            Upload(self.store, b"y.tar")
        upload.commit()
        with self.assertRaises(PermissionError):
            Upload(self.store, b"x.tar")
        self.assertEqual((self.root / "x.tar").read_bytes(), b"payload")

    def test_quota_includes_previous_files(self):
        (self.root / "old.tar").write_bytes(b"123")
        with patch.object(storage, "QUOTA", 6):
            upload = Upload(self.store, b"x.tar")
            upload.write(block(b"abc"))
            with self.assertRaises(PermissionError):
                upload.write(block(b"d", 3))
            with self.assertRaises(PermissionError):
                upload.commit()
        self.assertFalse((self.root / "x.tar").exists())

    def test_reserve_and_holes(self):
        for reserve, offset in ((2**62, 0), (0, 100)):
            with patch.object(storage, "RESERVE", reserve):
                upload = Upload(self.store, b"x.tar")
                with self.assertRaises(PermissionError):
                    upload.write(block(offset=offset))
                upload.close()

    def test_openssh(self):
        shutil.copy(storage.__file__, self.base / "storage.py")
        runner = self.base / "run"
        runner.write_text("#!/bin/sh\nexec " + shlex.join(
            [sys.executable, "-I", str(self.base / "storage.py")]) + "\n")
        runner.chmod(0o700)
        content = os.urandom(1200000)
        (self.base / "data").write_bytes(content)
        (self.base / "meta").write_text('{"file_path":"/backup/x.tar"}')
        result = subprocess.run(
            ["sftp", "-b", "-", "-D", str(runner)], cwd=self.base, text=True,
            input="cd /backup\nput data x.tar\nput meta .abc.metadata.json\n"
                  "ls -a\nget x.tar downloaded\nget .abc.metadata.json copy\n"
                  "rm x.tar\nrm .abc.metadata.json\n",
            capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / "downloaded").read_bytes(), content)
        self.assertEqual((self.base / "copy").read_bytes(), (self.base / "meta").read_bytes())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_verify(self):
        from check_backups import inventory, verify
        archive = self.root / "x.tar"
        archive.write_bytes(b"abc")
        meta = self.root / ".abc.metadata.json"
        meta.write_bytes(b"{}")
        saved = inventory(self.root, True)
        (self.root / "new.tar").write_bytes(b"def")
        self.assertEqual(verify(inventory(self.root, True), saved), [])
        archive.write_bytes(b"xyz")
        meta.unlink()
        self.assertEqual(verify(inventory(self.root, True), saved), [meta.name, archive.name])

    def test_delete_while_reading(self):
        (self.root / "x.tar").write_bytes(b"abc")
        with self.store.reader(b"x.tar"):
            with self.assertRaises(BlockingIOError):
                self.store.request(13, Packet(string(b"x.tar")))
        self.store.request(13, Packet(string(b"x.tar")))
        self.assertFalse((self.root / "x.tar").exists())
