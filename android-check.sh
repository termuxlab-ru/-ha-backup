#!/data/data/com.termux/files/usr/bin/bash
# This smoke test never runs setup.sh, sshd, or any boot scripts.
set -eu
umask 077
cd -- "$(dirname -- "$0")"
command -v python >/dev/null || { echo "Missing Python: pkg install python"; exit 2; }
command -v sftp >/dev/null || { echo "Missing SFTP client: pkg install openssh"; exit 2; }
python -I -c 'import os, sys; print("Python", sys.version.split()[0], "os.link:", hasattr(os, "link")); sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11+ required")'
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export TMPDIR="$work"
cp storage.py check_backups.py test_backups.py test_storage.py test_crash.py "$work/"
(
    cd "$work"
    if ! python -E -s -B -m unittest -v test_backups test_storage test_crash >result.log 2>&1; then
        tail -n 4 result.log
        echo "First error:"
        awk '/^(ERROR|FAIL): / { if (seen++) exit } seen {print}' result.log | tail -n 15
        python -I -c 'import os, sys; print("Python", sys.version.split()[0], "os.link:", hasattr(os, "link"))'
        exit 1
    fi
    tail -n 4 result.log
)
echo "HA BACKUP LOCAL TEST OK"
