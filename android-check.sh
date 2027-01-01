#!/data/data/com.termux/files/usr/bin/bash
# This smoke test never runs setup.sh, sshd, or any boot scripts.
set -eu
umask 077
cd -- "$(dirname -- "$0")"
command -v python >/dev/null || { echo "Missing Python: pkg install python"; exit 2; }
command -v sftp >/dev/null || { echo "Missing SFTP client: pkg install openssh"; exit 2; }
python -I -c 'import sys; print(sys.version.split()[0]); sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11+ required")'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export TMPDIR="$work"
cp storage.py check_backups.py test_backups.py test_storage.py test_crash.py "$work/"
(
    cd "$work"
    python -E -s -B -m unittest -v test_backups test_storage test_crash
)
echo "HA BACKUP LOCAL TEST OK"
