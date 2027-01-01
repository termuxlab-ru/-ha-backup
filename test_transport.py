"""Loopback only. No Android device or existing SSH configuration required."""
import asyncio
import errno
import getpass
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

from supervisor import config
from test_storage import metadata

try:
    import asyncssh
except ImportError:
    asyncssh = None


class TransportTests(unittest.TestCase):
    payload_bytes = 5 * 1024**2

    def setUp(self):
        sshd = shutil.which("sshd") or "/usr/sbin/sshd"
        if not Path(sshd).exists():
            self.skipTest("sshd is not installed")
        tmp = tempfile.TemporaryDirectory(dir=Path.home())
        self.addCleanup(tmp.cleanup)
        base = self.base = Path(tmp.name)
        (base / "storage").mkdir()
        (base / "bin").mkdir()
        (base / "bin/python").symlink_to(sys.executable)
        shutil.copy("storage.py", base)
        for name in ("host_key", "key", "other"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                            "-f", str(base / name)], check=True)
        (base / "authorized_keys").write_text("restrict " + (base / "key.pub").read_text())
        (base / "authorized_keys").chmod(0o600)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        settings = config(base, "192.168.1.1", base).replace(
            "192.168.1.1", "127.0.0.1").replace("Port 8023", f"Port {self.port}")
        (base / "sshd_config").write_text(settings)
        (base / "hosts").write_text(f"[127.0.0.1]:{self.port} " +
                                    (base / "host_key.pub").read_text())
        proc = subprocess.Popen([sshd, "-D", "-e", "-f", str(base / "sshd_config")],
                                stderr=None, text=True)
        self.addCleanup(self.stop_listener, proc, self.port)
        for _ in range(100):
            if proc.poll() is not None:
                self.fail("sshd exited during startup")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=.2):
                    break
            except OSError:
                time.sleep(.05)
        else:
            self.fail("sshd did not start")
        self.payload = os.urandom(self.payload_bytes)
        with tarfile.open(base / "data", "w") as tar:
            manifest = json.dumps({"slug": "abc", "name": "Тест HA",
                                   "date": "2026-12-20T10:00:00+00:00"}).encode()
            header = tarfile.TarInfo("./backup.json")
            header.size = len(manifest)
            tar.addfile(header, io.BytesIO(manifest))
            info = tarfile.TarInfo("sample.bin")
            info.size = len(self.payload)
            tar.addfile(info, io.BytesIO(self.payload))
        self.raw = (base / "data").read_bytes()
        (base / "meta").write_bytes(metadata(size=len(self.raw)))

    @staticmethod
    def stop_listener(proc, port):
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            raise AssertionError("Test sshd required forced shutdown")
        with socket.socket() as sock:
            sock.settimeout(2)
            result = sock.connect_ex(("127.0.0.1", port))
            if result != errno.ECONNREFUSED:
                raise AssertionError(f"Could not confirm port {port} closed: {result}")

    def client_command(self, key="key"):
        return ["sftp", "-F", "/dev/null", "-oIdentitiesOnly=yes",
                               "-oIdentityAgent=none", "-oGlobalKnownHostsFile=/dev/null",
                               "-oUserKnownHostsFile=hosts", "-oStrictHostKeyChecking=yes",
                               "-P", str(self.port), "-i", key, "-b", "-", "127.0.0.1"]

    def sftp(self, batch, key="key", timeout=30):
        return subprocess.run(self.client_command(key), cwd=self.base, input=batch,
                              text=True, capture_output=True, timeout=timeout)

    def test_loopback(self):
        denied = self.sftp("ls\n", "other")
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("Permission denied", denied.stderr, denied.stderr)
        result = self.sftp("cd /backup\nput data x.tar\nput meta .abc.metadata.json\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        for action in ("--save", "--verify"):
            check = subprocess.run([sys.executable, "check_backups.py", self.base / "storage",
                                    action, self.base / "baseline"], capture_output=True)
            self.assertEqual(check.returncode, 0, check.stderr)
        result = self.sftp("cd /backup\nget x.tar restored\nrm x.tar\nrm .abc.metadata.json\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.base / "restored").read_bytes() == self.raw,
                        "Downloaded TAR differs from source")
        with tarfile.open(self.base / "restored") as tar:
            self.assertEqual(tar.extractfile("sample.bin").read(), self.payload)
        self.assertEqual(list((self.base / "storage").iterdir()), [])

    @unittest.skipUnless(asyncssh, "AsyncSSH integration runs separately in CI")
    def test_asyncssh(self):
        asyncio.run(self.roundtrip())

    async def roundtrip(self):
        async with asyncssh.connect("127.0.0.1", port=self.port, username=getpass.getuser(),
                                    client_keys=[str(self.base / "key")],
                                    known_hosts=str(self.base / "hosts")) as ssh:
            async with ssh.start_sftp_client() as client:
                await client.chdir("/backup")
                self.assertEqual(await client.listdir(), [])
                async with client.open("/backup/x.tar", "wb") as stream:
                    for offset in range(0, len(self.raw), 4*1024**2):
                        await stream.write(self.raw[offset:offset+4*1024**2])
                meta = "/backup/.abc.metadata.json"
                async with client.open(meta, "w") as stream:
                    await stream.write((self.base / "meta").read_text())
                self.assertIn(".abc.metadata.json", await client.listdir())
                self.assertTrue(await client.exists(meta))
                async with client.open(meta) as stream:
                    path = json.loads(await stream.read())["file_path"]
                async with client.open(path, "rb") as stream:
                    self.assertEqual(await stream.read(), self.raw)
                await client.unlink(path)
                await client.unlink(meta)
