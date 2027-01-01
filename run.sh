#!/data/data/com.termux/files/usr/bin/bash
set -eu
umask 077
base="$HOME/.ha-backup"
[[ -d "$base" && ! -L "$base" && -f "$base/supervisor.py" && ! -L "$base/supervisor.py" ]] ||
  { echo "Missing or legacy installation. Refusing startup." >&2; exit 2; }
exec "$PREFIX/bin/python" -I "$base/supervisor.py"
