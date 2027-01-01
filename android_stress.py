"""Opt-in loopback stress test. No production config, keys or archives."""
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import unittest

import test_transport
from test_storage import metadata

MIB = 1024**2


def space(folder, needed):
    free = shutil.disk_usage(folder).free // MIB
    if free < needed:
        raise RuntimeError(f"Need {needed} MiB free, found {free} MiB. Stopping.")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


class RandomSource:
    @staticmethod
    def read(size):
        return os.urandom(size)


class Stress(unittest.TestCase):
    def test_roundtrip(self):
        space(Path.home(), 1400)
        fixture = test_transport.TransportTests("test_loopback")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.base = fixture.base
        self.store = self.base / "storage"
        self.results = []
        for size in (100, 500):
            self.transfer(size)

    def interrupt(self):
        command = self.fixture.client_command()
        command[1:1] = ["-l", "8192"]  # Keep a generous window for observing a partial write.
        incoming = self.store / ".incoming"
        with subprocess.Popen(command, cwd=self.base, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL) as client:
            try:
                client.stdin.write(b"cd /backup\nput data x.tar\n")
                client.stdin.flush()
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if client.poll() is not None:
                        self.fail("SFTP client exited before interruption")
                    if incoming.exists() and incoming.stat().st_size >= 256 * 1024:
                        self.assertLess(incoming.stat().st_size, (self.base / "data").stat().st_size)
                        break
                    time.sleep(.05)
                else:
                    self.fail("No in-progress write observed")
            finally:
                client.kill()
                client.wait(timeout=10)
        for _ in range(200):
            if not any(self.store.iterdir()):
                print("Interrupted upload cleaned up; retrying same name", flush=True)
                return
            time.sleep(.05)
        self.fail("Partial files remain after disconnect")

    def batch(self, instructions):
        start = time.monotonic()
        result = self.fixture.sftp("cd /backup\n" + instructions, timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr[-500:])
        return time.monotonic() - start

    def transfer(self, size):
        print(f"Preparing {size} MiB payload", flush=True)
        space(self.base, 2 * size + 384)
        source = self.base / "data"
        restored = self.base / "restored"
        with tarfile.open(source, "w") as archive:
            member = tarfile.TarInfo("sample.bin")
            member.size = size * MIB
            archive.addfile(member, RandomSource())
        expected = sha(source)
        (self.base / "meta").write_bytes(metadata(size=source.stat().st_size))
        if size == 100:
            self.interrupt()
        space(self.base, size + 320)
        up = self.batch("put data x.tar\nput meta .abc.metadata.json\n")
        self.assertEqual(sha(self.store / "x.tar"), expected)
        source.unlink()
        print(f"{size} MiB upload OK ({size/up:.1f} MiB/s)", flush=True)
        space(self.base, size + 320)
        down = self.batch("get x.tar restored\n")
        self.assertEqual(sha(restored), expected)
        restored.unlink()
        self.batch("rm x.tar\nrm .abc.metadata.json\n")
        self.assertEqual(list(self.store.iterdir()), [])
        self.results.append(f"{size} MiB | up {size/up:.1f} down {size/down:.1f} MiB/s | SHA-256 OK")
        print(f"{size} MiB download OK ({size/down:.1f} MiB/s) | SHA-256 OK", flush=True)


def stop(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    os.umask(0o077)
    for tool in ("sftp", "sshd", "ssh", "ssh-keygen"):
        if not shutil.which(tool):
            sys.exit(f"Missing {tool}. Termux package: openssh")
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    test = Stress("test_roundtrip")
    result = unittest.TextTestRunner().run(test)
    if not result.wasSuccessful() or result.skipped:
        sys.exit(1)
    print("Disconnect cleanup + retry OK", *test.results, sep="\n")
    print("Port closed | HA STRESS TEST OK")
