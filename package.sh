#!/usr/bin/env bash
# Package only reviewed source files from a committed revision.
set -euo pipefail
umask 077
out=${1:?Supply a new output directory}
mkdir -- "$out"
out=$(cd "$out" && pwd)
revision=$(git rev-parse --verify HEAD)
archive="ha-backup-lab-$revision.zip"
git archive --format=zip --prefix=ha-backup/ -o "$out/$archive" "$revision" -- \
    README.md RELEASE.md package.sh setup.sh run.sh storage.py supervisor.py check_backups.py \
    android-check.sh android-sftp.sh android_stress.py android_background.py \
    test_storage.py test_backups.py test_crash.py test_background.py \
    test_supervisor.py test_transport.py ha_integration.py ci-network.sh .github/workflows/tests.yml
cd "$out"
sha256sum "$archive" | tee SHA256SUMS
sha256sum -c SHA256SUMS
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
unzip -q "$archive" -d "$work"
cd "$work/ha-backup"
for script in *.sh; do bash -n "$script"; done
bash android-check.sh
bash android-sftp.sh
