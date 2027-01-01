#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
umask 077
[[ ${HA_BACKUP_LAB_ONLY:-} == 1 ]] || { echo "Lab only. Read README.md first." >&2; exit 2; }
: "${PREFIX:?Run in Termux}"
[[ $# == 2 ]] || { echo "Usage: bash setup.sh LAN_IPV4 PUBLIC_KEY_FILE"; exit 2; }
ip=$1
key=$2
base="$HOME/.ha-backup"
[[ ! -e "$base" && ! -L "$base" ]] || { echo "Existing configuration. Refusing overwrite."; exit 2; }
pkg install -y openssh python
src=$(cd "$(dirname "$0")" && pwd)
config=$("$PREFIX/bin/python" -I "$src/supervisor.py" "$ip")
[[ $(awk 'NF { n++ } END { print n+0 }' "$key") == 1 ]] || exit 2
read -r type blob rest < "$key" || [[ -n ${blob:-} ]]
[[ "$type" == ssh-ed25519 && "$blob" =~ ^[A-Za-z0-9+/]+=*$ ]] || exit 2
mkdir -m 700 "$base"
# Only remove files from this new, not-yet-active installation on failure.
rollback() {
  rm -f -- "$base"/{client.pub,authorized_keys,host_key,host_key.pub,storage.py,supervisor.py,lan_ip,sshd_config}
  rmdir "$base/storage" "$base" 2>/dev/null || true
}
trap rollback EXIT
mkdir -m 700 "$base/storage"
printf '%s %s\n' "$type" "$blob" > "$base/client.pub"
ssh-keygen -l -f "$base/client.pub" >/dev/null
printf 'restrict %s %s\n' "$type" "$blob" > "$base/authorized_keys"
cp "$src/storage.py" "$src/supervisor.py" "$base/"
echo "$ip" > "$base/lan_ip"
ssh-keygen -q -t ed25519 -N '' -f "$base/host_key"
echo "$config" > "$base/sshd_config"
"$PREFIX/bin/sshd" -t -f "$base/sshd_config"
ssh-keygen -lf "$base/host_key.pub"
echo "SFTP user: $(whoami), port 8023, path /backup"
trap - EXIT
echo "Start: bash run.sh"
