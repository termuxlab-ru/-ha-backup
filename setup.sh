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
python - "$ip" <<'PY'
import ipaddress, sys
ip = ipaddress.IPv4Address(sys.argv[1])
if not any(ip in ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
    sys.exit("RFC1918 address required")
PY
read -r type blob rest < "$key" || [[ -n ${blob:-} ]]
[[ "$type" == ssh-ed25519 && "$blob" =~ ^[A-Za-z0-9+/]+=*$ ]] || exit 2
mkdir -m 700 "$base"
mkdir -m 700 "$base/storage"
printf '%s %s\n' "$type" "$blob" > "$base/client.pub"
ssh-keygen -l -f "$base/client.pub" >/dev/null
printf 'restrict %s %s\n' "$type" "$blob" > "$base/authorized_keys"
cp "$(dirname "$0")/storage.py" "$base/storage.py"
ssh-keygen -q -t ed25519 -N '' -f "$base/host_key"
cat > "$base/sshd_config" <<CONFIG
Port 8023
ListenAddress $ip
HostKey $base/host_key
PidFile $base/sshd.pid
AuthorizedKeysFile $base/authorized_keys
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowUsers $(whoami)
DisableForwarding yes
PermitTTY no
PermitUserRC no
PermitUserEnvironment no
ForceCommand $PREFIX/bin/python -I $base/storage.py
Subsystem sftp $PREFIX/bin/python -I $base/storage.py
CONFIG
"$PREFIX/bin/sshd" -t -f "$base/sshd_config"
ssh-keygen -lf "$base/host_key.pub"
echo "SFTP user: $(whoami), port 8023, path /backup"
echo "Start: sshd -D -e -f $base/sshd_config"
