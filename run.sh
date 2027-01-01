#!/data/data/com.termux/files/usr/bin/bash
# Optional Termux:Boot entry point, installed only by explicit user action.
set -eu
umask 077
base="$HOME/.ha-backup"
[[ -d "$base" && ! -L "$base" && -f "$base/sshd_config" ]] || exit 2
cd "$base"
[[ ! -L server.log ]] || exit 2
if [[ -f server.log ]] && (( $(wc -c <server.log) > 1048576 )); then
  mv -f server.log server.log.old
fi
exec >>server.log 2>&1
date -u
notify_failure() {
  echo "HA Backup stopped ($1)"
  if command -v termux-notification >/dev/null; then
    termux-notification --id ha-backup --title 'HA Backup' --content "SFTP stopped ($1). Check server.log." || true
  fi
}
trap 'rc=$?; if (( rc )); then notify_failure "$rc"; fi' EXIT
"$PREFIX/bin/sshd" -t -f "$base/sshd_config"
"$PREFIX/bin/sshd" -D -e -f "$base/sshd_config"
