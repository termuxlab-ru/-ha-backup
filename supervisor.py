"""Start only a freshly generated, restricted HA Backup configuration."""
import fcntl
import ipaddress
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import pwd
import shutil
import signal
import socket
import subprocess
import sys
import time


def address(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in ipaddress.ip_network(n) for n in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("RFC1918 LAN address required")
    return str(ip)


def config(base, ip, prefix):
    command = f"{prefix}/bin/python -I {base}/storage.py"
    return f"""Port 8023
ListenAddress {address(ip)}
HostKey {base}/host_key
PidFile {base}/sshd.pid
AuthorizedKeysFile {base}/authorized_keys
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowUsers {pwd.getpwuid(os.getuid()).pw_name}
DisableForwarding yes
PermitTTY no
PermitUserRC no
PermitUserEnvironment no
ForceCommand {command}
Subsystem sftp {command}
"""


def validate(base, prefix):
    for name in ("lan_ip", "storage.py", "storage", "host_key",
                 "authorized_keys", "sshd_config", "server.log", "server.log.1", "lock"):
        if (base / name).is_symlink():
            raise ValueError("Unexpected symlink")
    ip = address((base / "lan_ip").read_text().strip())
    if (base / "sshd_config").read_bytes() != config(base, ip, prefix).encode():
        raise ValueError("Unexpected or legacy sshd configuration")
    if not (base / "storage.py").is_file() or not (base / "storage").is_dir():
        raise ValueError("Incomplete installation")
    return ip


def logger(base):
    log = logging.getLogger("ha-backup")
    log.setLevel(logging.INFO)
    handler = RotatingFileHandler(base / "server.log", maxBytes=1024**2, backupCount=1)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    return log


def available(ip):
    with socket.socket() as sock:
        try:
            sock.bind((ip, 0))
            return True
        except OSError:
            return False


def notify(message):
    tool = shutil.which("termux-notification")
    if tool:
        try:
            subprocess.run([tool, "--id", "ha-backup", "--title", "HA Backup",
                            "--content", message], timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass


def wait_lan(ip, log):
    delay = 2
    while not available(ip):
        log.warning("LAN address unavailable, retrying in %ds", delay)
        time.sleep(delay)
        delay = min(delay * 2, 60)


def start(base, prefix):
    ip = validate(base, prefix)
    with (base / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        log = logger(base)
        sshd = str(prefix / "bin/sshd")
        args = ["-f", str(base / "sshd_config")]
        subprocess.run([sshd, "-t", *args], check=True)
        while True:
            wait_lan(ip, log)
            log.info("Starting SFTP")
            with subprocess.Popen([sshd, "-D", "-e", *args], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT) as proc:
                try:
                    for line in iter(lambda: proc.stdout.readline(4096), b""):
                        log.info("%s", line.decode(errors="replace").rstrip())
                    code = proc.wait()
                finally:
                    if proc.poll() is None:
                        proc.terminate()
            log.info("sshd stopped with code %s", code)
            if code == 0 or available(ip):
                return code
            time.sleep(2)


if __name__ == "__main__":
    os.umask(0o077)
    base = Path.home() / ".ha-backup"
    prefix = Path(os.environ["PREFIX"])
    if len(sys.argv) == 2:
        print(config(base, sys.argv[1], prefix), end="")
    else:
        if base.is_symlink() or base != Path(__file__).parent:
            sys.exit("Unexpected installation path")
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        try:
            rc = start(base, prefix)
        except KeyboardInterrupt:
            sys.exit(0)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(error, file=sys.stderr)
            rc = 1
        if rc:
            notify("SFTP failed. Check configuration and server.log.")
        sys.exit(rc)
