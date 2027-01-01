#!/data/data/com.termux/files/usr/bin/bash
# Real SSH transport, restricted to the current device.
set -eu
umask 077
cd -- "$(dirname -- "$0")"
for tool in python sshd ssh-keygen ssh sftp; do
    command -v "$tool" >/dev/null || {
        echo "Missing $tool. Termux packages: python openssh" >&2
        exit 2
    }
done
export LC_ALL=C
export PYTHONUTF8=1
echo "HA Backup | 127.0.0.1 | temporary SSH keys"
python -E -s -B -X utf8 - <<'PY'
import os
import shutil
import signal
import sys
import unittest
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("Python 3.11+ required")
if shutil.disk_usage(Path.home()).free < 320 * 1024**2:
    sys.exit("At least 320 MiB free required")
from test_transport import TransportTests


def interrupted(*_):
    raise KeyboardInterrupt


signal.signal(signal.SIGTERM, interrupted)
signal.signal(signal.SIGHUP, interrupted)
suite = unittest.TestSuite([TransportTests("test_loopback")])
outcome = unittest.TextTestRunner(verbosity=2).run(suite)
if outcome.skipped or outcome.testsRun != 1 or not outcome.wasSuccessful():
    sys.exit(1)
print("Wrong key rejected | 5 MiB payload verified")
print("Test server stopped | port closed")
print("HA SFTP TEST OK")
PY
