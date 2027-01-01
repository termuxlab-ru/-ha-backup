import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import supervisor


class StartupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.base = self.home / ".ha-backup"
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        (bin_dir / "python").symlink_to(sys.executable)
        for name in ("pkg", "sshd"):
            tool = bin_dir / name
            tool.write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\n')
            tool.chmod(0o700)
        self.env = dict(os.environ, HOME=str(self.home), PREFIX=str(self.home),
                        PATH=str(bin_dir) + ":" + os.environ["PATH"], HA_BACKUP_LAB_ONLY="1")

    def command(self, *args):
        return subprocess.run(["bash", *args], env=self.env, timeout=15,
                              capture_output=True, text=True)

    def test_bad_key_retry_and_config(self):
        key = self.home / "bad.pub"
        key.write_text("ssh-ed25519 AAAA\n")
        self.assertNotEqual(self.command("setup.sh", "192.168.1.25", key).returncode, 0)
        self.assertFalse(self.base.exists())
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                        "-f", str(self.home / "good")], check=True)
        args = ("setup.sh", "192.168.1.25", self.home / "good.pub")
        setup = self.command(*args)
        self.assertEqual(setup.returncode, 0, setup.stderr)
        self.assertEqual(supervisor.validate(self.base, self.home), "192.168.1.25")
        self.assertNotEqual(self.command(*args).returncode, 0)
        (self.base / "sshd_config").write_text("ForceCommand internal-sftp\n")
        with self.assertRaises(ValueError):
            supervisor.validate(self.base, self.home)

    def test_legacy_config_rejected(self):
        self.base.mkdir()
        (self.base / "sshd_config").write_text("ForceCommand internal-sftp\n")
        self.assertNotEqual(self.command("run.sh").returncode, 0)
        self.assertFalse((self.home / "calls").exists())

    def test_lan_retry(self):
        with patch("supervisor.available", side_effect=[False]*7 + [True]),              patch("supervisor.time.sleep") as sleep:
            supervisor.wait_lan("192.168.1.25", Mock())
            self.assertEqual([x.args[0] for x in sleep.call_args_list], [2,4,8,16,32,60,60])

    def test_log_rotates_live(self):
        log = supervisor.logger(self.home)
        try:
            for _ in range(650):
                log.info("a" * 4096)
            for name in ("server.log", "server.log.1"):
                self.assertLessEqual((self.home / name).stat().st_size, 1024**2)
        finally:
            for handler in log.handlers[:]:
                handler.close()
                log.removeHandler(handler)
