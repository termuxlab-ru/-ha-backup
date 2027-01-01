import json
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


def hardlink(source, target):
    import errno
    if not hasattr(os, "link"):
        return False
    try:
        os.link(source, target)
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOSYS, errno.EOPNOTSUPP):
            raise
        return False
    return True


def block(data=b"payload", offset=0):
    return Packet(offset.to_bytes(8, "big") + string(data))


def metadata(name="x.tar", size=7, uid="abc"):
    return json.dumps({"file_path": "/backup/" + name,
                       "metadata": {"backup_id": uid, "size": size,
                                    "addons": [], "folders": [], "extra_metadata": {},
                                    "date": "2026-12-20T10:00:00+00:00",
                                    "name": "Тест HA", "protected": False,
                                    "database_included": False,
                                    "homeassistant_included": False,
                                    "homeassistant_version": None}}).encode()


def finish(upload):
    upload.finish_archive()
    upload.begin_metadata(b".abc.metadata.json")
    upload.write(block(metadata(upload.name.decode())))
    upload.commit()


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
        names = [b"link.tar"]
        if hardlink(outside, self.root / "hard.tar"):
            names.append(b"hard.tar")
        else:
            with self.assertRaises(PermissionError):
                storage.regular(os.stat_result((0o100600, 1, 1, 2, 0, 0, 6, 0, 0, 0)))
        self.assertEqual(self.store.listing(), [])
        for name in names:
            with self.assertRaises(PermissionError):
                self.store.request(3, Packet(string(name) + u32(1)))
            with self.assertRaises(FileExistsError):
                upload = Upload(self.store, name)
                upload.write(block())
                finish(upload)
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
        finish(upload)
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
        shell = shutil.which("sh")
        self.assertIsNotNone(shell)
        runner.write_text(f"#!{shell}\nexec " + shlex.join(
            [sys.executable, "-I", str(self.base / "storage.py")]) + "\n")
        runner.chmod(0o700)
        content = os.urandom(1200000)
        (self.base / "data").write_bytes(content)
        (self.base / "meta").write_bytes(metadata(size=len(content)))
        result = subprocess.run(
            ["sftp", "-F", os.devnull, "-b", "-", "-D", str(runner)], cwd=self.base, text=True,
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
        meta.write_bytes(metadata(size=3))
        saved = inventory(self.root, True)
        (self.root / "new.tar").write_bytes(b"def")
        self.assertEqual(verify(inventory(self.root, True), saved), ["new.tar"])
        (self.root / ".new.metadata.json").write_bytes(metadata("new.tar", 3, "new"))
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

    def test_disconnect_between_uploads(self):
        other = Store(self.root)
        key = other.request(3, Packet(string(b"x.tar") + u32(26)))[1:]
        other.request(6, Packet(key + block().data))
        other.request(4, Packet(key))
        self.assertEqual(self.store.listing(), [])
        other.close()
        self.assertEqual(list(self.root.iterdir()), [])
        upload = Upload(self.store, b"x.tar")
        upload.write(block())
        finish(upload)

    def test_recover_after_link_before_cleanup(self):
        (self.root / ".incoming").write_bytes(b"12345")
        if not hardlink(self.root / ".incoming", self.root / "x.tar"):
            # Same quota boundary after a fully committed rename.
            (self.root / ".incoming").rename(self.root / "x.tar")
        with patch.object(storage, "QUOTA", 7):
            upload = Upload(self.store, b"y.tar")
            with self.assertRaises(PermissionError):
                upload.write(block(b"abc"))
            upload.close()
        self.assertEqual(self.store.stat(b"x.tar").st_size, 5)

    def test_reject_bad_pairs(self):
        for raw in (b"{}", b"invalid", metadata("other.tar"), metadata(size=2),
                    metadata(uid="wrong"), metadata("../x.tar")):
            upload = Upload(self.store, b"x.tar")
            upload.write(block())
            upload.finish_archive()
            upload.begin_metadata(b".abc.metadata.json")
            upload.write(block(raw))
            with self.assertRaises((ValueError, PermissionError)):
                upload.commit()
            self.assertEqual(list(self.root.iterdir()), [])

    def test_no_room_for_metadata(self):
        with patch.object(storage, "QUOTA", 7):
            upload = Upload(self.store, b"x.tar")
            upload.write(block())
            upload.finish_archive()
            upload.begin_metadata(b".abc.metadata.json")
            with self.assertRaises(PermissionError):
                upload.write(block(metadata()))
            with self.assertRaises(PermissionError):
                upload.commit()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_metadata_preserved(self):
        existing = self.root / ".abc.metadata.json"
        existing.write_bytes(b"original")
        upload = Upload(self.store, b"x.tar")
        upload.write(block())
        with self.assertRaises(FileExistsError):
            finish(upload)
        self.assertEqual(existing.read_bytes(), b"original")
        self.assertFalse((self.root / "x.tar").exists())

    def test_offline_incomplete(self):
        (self.root / "x.tar").write_bytes(b"bad")
        baseline = self.base / "baseline.json"
        result = subprocess.run([sys.executable, "check_backups.py", str(self.root),
                                 "--save", str(baseline)], capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(baseline.exists())
        self.assertIn(b"invalid_pairs", result.stdout)

    def test_incomplete_ha_schema(self):
        raw = json.loads(metadata())
        del raw["metadata"]["addons"]
        with self.assertRaises(ValueError):
            storage.metadata_target(b".abc.metadata.json", json.dumps(raw).encode())

    def test_no_free_metadata_slot(self):
        with patch.object(storage, "MAX_FILES", 1):
            with self.assertRaises(PermissionError):
                Upload(self.store, b"x.tar")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_inventory_preserves_recovery_files(self):
        from check_backups import inventory
        names = (*storage.STAGING, ".pair")
        for name in names:
            (self.root / name).write_bytes(b"keep")
        with self.assertRaisesRegex(RuntimeError, "Unfinished"):
            inventory(self.root, True)
        for name in names:
            self.assertEqual((self.root / name).read_bytes(), b"keep")

    def test_inventory_during_upload(self):
        from check_backups import inventory
        upload = Upload(self.store, b"x.tar")
        upload.write(block())
        with self.assertRaises(BlockingIOError):
            inventory(self.root, True)
        finish(upload)
        self.assertEqual(inventory(self.root, True)["invalid_pairs"], [])

    def test_baseline_validation(self):
        from check_backups import inventory, verify
        (self.root / "x.tar").write_bytes(b"payload")
        (self.root / ".abc.metadata.json").write_bytes(metadata())
        valid = inventory(self.root, True)
        for records in ([], valid["files"][:1], valid["files"] * 2, [None],
                        [{"name": "x.tar", "size": 7, "sha256": "bad"}]):
            with self.assertRaises(ValueError):
                verify(valid, {"files": records})
        self.assertEqual(verify(valid, valid), [])

    def test_baseline_destination(self):
        (self.root / "x.tar").write_bytes(b"payload")
        (self.root / ".abc.metadata.json").write_bytes(metadata())
        cmd = [sys.executable, "check_backups.py", self.root, "--save"]
        inside = self.root / "baseline.json"
        outside = self.base / "baseline.json"
        self.assertEqual(subprocess.run(cmd + [inside], capture_output=True).returncode, 2)
        self.assertFalse(inside.exists())
        subprocess.run(cmd + [outside], capture_output=True, check=True)
        self.assertEqual(outside.stat().st_mode & 0o777, 0o600)
        self.assertEqual(subprocess.run(cmd + [outside], capture_output=True).returncode, 2)
