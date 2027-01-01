#!/usr/bin/env bash
# Disposable GitHub-hosted Linux runner. Only iproute2 and namespace entry need sudo.
set -euo pipefail
umask 077
lab=$(mktemp -d "$HOME/ha-network.XXXXXXXX")
server="ha-s-$$"
client="ha-c-$$"
ip=192.168.119.1
base="$lab/.ha-backup"
user=$(id -un)
cleanup() {
  set +e
  if [[ -f "$base/server.log" ]]; then tail -30 "$base/server.log"; fi
  for ns in "$client" "$server"; do
    sudo ip netns pids "$ns" 2>/dev/null | xargs -r kill -TERM
    sudo ip netns del "$ns" 2>/dev/null
  done
  rm -rf -- "$lab"
}
trap cleanup EXIT
sudo ip netns add "$server"
sudo ip netns add "$client"
sudo ip -n "$server" link add srv type veth peer name cli netns "$client"
sudo ip -n "$client" addr add 192.168.119.2/30 dev cli
sudo ip -n "$client" link set cli up
sudo ip -n "$server" link set srv up
for ns in "$client" "$server"; do sudo ip -n "$ns" link set lo up; done
mkdir -p "$lab/bin" "$lab/.termux/boot"
ln -s "$(command -v python)" "$lab/bin/python"
ln -s /usr/sbin/sshd "$lab/bin/sshd"
# Packages are already installed on the runner.
ln -s /usr/bin/true "$lab/bin/pkg"
ssh-keygen -q -t ed25519 -N '' -f "$lab/client"
env HOME="$lab" PREFIX="$lab" PATH="$lab/bin:$PATH" HA_BACKUP_LAB_ONLY=1 \
    bash setup.sh "$ip" "$lab/client.pub"
install -m 700 run.sh "$lab/.termux/boot/ha-backup"
start_server() {
  sudo ip netns exec "$server" sudo -u "$user" env HOME="$lab" PREFIX="$lab" \
      bash "$lab/.termux/boot/ha-backup" &
  launcher=$!
}
wait_for_port() {
  for _ in {1..60}; do
    if sudo ip netns exec "$server" ss -Hltn | grep -q "$ip:8023 "; then return; fi
    sleep .25
  done
  echo "No listener" >&2
  exit 1
}
stop_server() {
  kill -TERM "$(cat "$base/sshd.pid")"
  wait "$launcher"
  if sudo ip netns exec "$server" ss -Hltn | grep -q ':8023 '; then exit 1; fi
}
start_server
for _ in {1..40}; do
  if grep -qs 'LAN address unavailable' "$base/server.log"; then break; fi
  sleep .25
done
grep -q 'LAN address unavailable' "$base/server.log"
sudo ip -n "$server" addr add "$ip/30" dev srv
wait_for_port
echo "Delayed LAN startup OK"
echo "[$ip]:8023 $(cat "$base/host_key.pub")" > "$lab/hosts"
python - "$lab" <<'PY'
from pathlib import Path
import sys, tarfile
from test_storage import metadata
root = Path(sys.argv[1])
with tarfile.open(root / "payload", "w") as archive:
    archive.add("README.md", arcname="README.md")
(root / "meta").write_bytes(metadata(size=(root / "payload").stat().st_size))
PY
transfer() {
  sudo ip netns exec "$client" sudo -u "$user" sftp -b - -F /dev/null \
      -oIdentityAgent=none -oIdentitiesOnly=yes -oConnectTimeout=5 \
      -oStrictHostKeyChecking=yes -oUserKnownHostsFile="$lab/hosts" \
      -i "$lab/client" -P 8023 "$user@$ip"
}
transfer <<BATCH
cd /backup
put $lab/payload x.tar
put $lab/meta .abc.metadata.json
BATCH
stop_server
start_server
wait_for_port
transfer <<BATCH
cd /backup
get x.tar $lab/download
get .abc.metadata.json $lab/download-meta
rm x.tar
rm .abc.metadata.json
BATCH
cmp "$lab/payload" "$lab/download"
cmp "$lab/meta" "$lab/download-meta"
stop_server
echo "Two network namespaces | SFTP across service restart OK"
