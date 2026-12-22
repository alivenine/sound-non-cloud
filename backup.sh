#!/bin/bash
# Twice-monthly backup of sound-non-cloud (settings + audio). Keeps 90 days, locally and on OneDrive.
set -euo pipefail
umask 077
STACK=/etc/komodo/stacks/sound-non-cloud
SHARE=/home/alivenine/smbshare/External/extsharing/Download
OUT=/home/alivenine/backups/sound-non-cloud
REMOTE=onedrive:scicca-ghost-backups/sound-non-cloud
F="$OUT/sound-non-cloud-$(date +%F).tar"
[ -d "$SHARE/sound-non-cloud" ] || { echo "$(date -Is) FAIL music folder missing"; exit 1; }
mkdir -p "$OUT"
# audio is already compressed, so no gzip; tar exit 1 only means a file changed while reading
# .env holds the SoundCloud token, so it stays out
tar -cf "$F" --exclude='*.part' --exclude='.env' --exclude='pylib' -C / "${STACK#/}" "${SHARE#/}/sound-non-cloud" || [ $? -eq 1 ]
tar -tf "$F" >/dev/null
rclone copy "$F" "$REMOTE"
# prune only after the new copy is safely uploaded
find "$OUT" -name 'sound-non-cloud-*.tar' -mtime +90 -delete
rclone delete "$REMOTE" --min-age 90d --include 'sound-non-cloud-*.tar'
echo "$(date -Is) ok $F $(du -h "$F" | cut -f1)"
