"""Loopback SFTP probes at fixed elapsed-time deadlines, without a wake lock."""
import argparse
import contextlib
import hashlib
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
import time

from test_transport import TransportTests


def elapsed():
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.time()


def schedule(probe, report, count=10, interval=60, tolerance=15,
             clock=elapsed, sleep=time.sleep):
    start = clock()
    missed = 0
    worst = 0
    for index in range(1, count + 1):
        due = start + index * interval
        now = clock()
        while now < due:
            if now < start - 1:
                raise RuntimeError("Clock changed during test")
            sleep(min(30 if interval >= 900 else 10, due - now))
            now = clock()
        delay = now - due
        if delay <= tolerance:
            probe()
            delay = clock() - due
        worst = max(worst, delay)
        if delay > tolerance:
            missed += 1
            report(f"{index}/{count} LATE +{delay:.1f}s")
        else:
            report(f"{index}/{count} SHA-256 OK +{delay:.1f}s")
    return missed, worst


def run(report, quick, day=False):
    fixture = TransportTests("test_loopback")
    # Use a cleanup stack so teardown errors cannot be swallowed by unittest.
    with contextlib.ExitStack() as stack:
        fixture.addCleanup = stack.callback
        if day:
            fixture.payload_bytes = 256 * 1024
        fixture.setUp()
        expected = hashlib.sha256(fixture.raw).digest()
        restored = fixture.base / "restored"

        def probe():
            restored.unlink(missing_ok=True)
            result = fixture.sftp("cd /backup\nput data x.tar\nput meta .abc.metadata.json\n"
                                  "get x.tar restored\nrm x.tar\nrm .abc.metadata.json\n")
            if result.returncode:
                raise RuntimeError(result.stderr[-400:])
            with restored.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").digest() != expected:
                    raise RuntimeError("SHA-256 mismatch")
            if any((fixture.base / "storage").iterdir()):
                raise RuntimeError("Storage did not empty")

        probe()
        if quick:
            report("CI smoke test only")
            missed, worst = schedule(probe, report, 2, 2, 1.9)
        elif day:
            report("24H START | 96 checks every 15 min | 127.0.0.1")
            missed, worst = schedule(probe, report, count=96, interval=900, tolerance=60)
        else:
            report("LOCK SCREEN NOW | 10 min | 127.0.0.1")
            missed, worst = schedule(probe, report)
    report(f"Port closed | late slots: {missed} | max delay: {worst:.1f}s")
    if missed:
        report("HA BACKGROUND DELAY")
        return 2
    report("SMOKE OK" if quick else ("HA 24H TEST OK" if day else "HA BACKGROUND TEST OK"))
    return 0


def stop(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--smoke", action="store_true")
    mode.add_argument("--day", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    for tool in ("sftp", "sshd", "ssh", "ssh-keygen"):
        if not shutil.which(tool):
            sys.exit(f"Missing {tool}. Termux package: openssh")
    if shutil.disk_usage(Path.home()).free < 320 * 1024**2:
        sys.exit("Need 320 MiB free")
    signal.signal(signal.SIGHUP, stop)
    signal.signal(signal.SIGTERM, stop)
    with tempfile.NamedTemporaryFile(mode="w", prefix="ha-bg-", suffix=".log",
                                     dir=Path.home(), delete=args.smoke) as log:
        def report(message):
            line = time.strftime("%H:%M:%S ") + message
            print(line, file=log, flush=True)
            print(line, flush=True)

        print("Log:", log.name, flush=True)
        try:
            return run(report, args.smoke, args.day)
        except KeyboardInterrupt:
            report("Stopped")
            return 130
        except Exception as exc:
            report(f"HA BACKGROUND FAILED: {type(exc).__name__} {exc}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
