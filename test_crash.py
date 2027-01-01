"""Stop only a disposable child, never a device or an existing service."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest

from storage import Store, Upload
from test_storage import block, finish, metadata


def worker(folder, step):
    store = Store(folder)
    upload = Upload(store, b"x.tar")
    upload.write(block())
    upload.finish_archive()
    upload.begin_metadata(b".abc.metadata.json")
    upload.write(block(metadata()))
    count = 0

    def stop_after(fn):
        def call(*args, **kwargs):
            nonlocal count
            result = fn(*args, **kwargs)
            count += 1
            if count == step:
                os.kill(os.getpid(), signal.SIGKILL)
            return result
        return call

    for name in ("rename", "unlink"):
        setattr(os, name, stop_after(getattr(os, name)))
    upload.commit()


class CrashRecoveryTests(unittest.TestCase):
    def test_publication_boundaries(self):
        for step in range(1, 6):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "existing.tar").write_bytes(b"untouched")
                proc = subprocess.run([sys.executable, __file__, folder, str(step)],
                                      timeout=15, capture_output=True, text=True)
                self.assertEqual(proc.returncode, -signal.SIGKILL, proc.stderr[-900:])
                store = Store(root)
                try:
                    if step < 4:
                        self.assertEqual(os.listdir(root), ["existing.tar"])
                        upload = Upload(store, b"x.tar")
                        upload.write(block())
                        finish(upload)
                    self.assertEqual((root / "x.tar").read_bytes(), b"payload")
                    self.assertEqual((root / ".abc.metadata.json").read_bytes(), metadata())
                    self.assertEqual((root / "existing.tar").read_bytes(), b"untouched")
                    self.assertEqual(len(os.listdir(root)), 3)
                finally:
                    store.close()


if __name__ == "__main__" and len(sys.argv) == 3:
    worker(sys.argv[1], int(sys.argv[2]))
