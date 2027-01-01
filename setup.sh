#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
umask 077
if [[ "${HA_BACKUP_UNSAFE_LAB_ONLY:-}" != 1 ]]; then
  echo "Blocked: SFTP filesystem isolation is not implemented. Dedicated disposable lab only." >&2
  exit 2
fi
: "${PREFIX:?Run in Termux}"
[[ $# == 2 ]] || { echo "Usage: bash setup.sh LAN_IPV4 PUBLIC_KEY_FILE"; exit 2; }
ip=$1
key=$2
pkg install -y openssh python
python -c 'import ipaddress,sys; a=ipaddress.IPv4Address(sys.argv[1]); assert a.is_private and not a.is_loopback and not a.is_unspecified and not a.is_link_local' "$ip"
ssh-keygen -l -f "$key" >/dev/null
[[ $(awk 'NF{n++} END{print n+0}' "$key") == 1 ]] || exit 2
read -r type blob rest < "$key"
[[ "$type" == ssh-ed25519 ]] || { echo "Use an Ed25519 public key"; exit 2; }
base="$HOME/.ha-backup"
mkdir -p "$base/storage"
chmod 700 "$base" "$base/storage"
[[ ! -L "$base" && ! -L "$base/storage" ]] || exit 2
[[ ! -e "$base/sshd_config" ]] || { echo "Already configured; refusing overwrite"; exit 2; }
printf 'restrict %s %s\n' "$type" "$blob" > "$base/authorized_keys"
ssh-keygen -q -t ed25519 -N '' -f "$base/host_key"
cat > "$base/sshd_config" <<EOF
Port 8023
ListenAddress $ip
HostKey $base/host_key
PidFile $base/sshd.pid
AuthorizedKeysFile $base/authorized_keys
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
AllowUsers $(whoami)
DisableForwarding yes
PermitTTY no
ForceCommand internal-sftp -d $base/storage
Subsystem sftp internal-sftp
EOF
"$PREFIX/bin/sshd" -t -f "$base/sshd_config"
echo "Configured. Start manually: sshd -D -e -f $base/sshd_config"
echo "SFTP user: $(whoami); port: 8023; path: $base/storage"
