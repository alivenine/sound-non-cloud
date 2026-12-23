#!/bin/bash
# Twice-monthly backup of sound-non-cloud (settings + audio). Keeps 90 days, locally and on OneDrive.
set -euo pipefail
umask 077
STACK=$(dirname "$(readlink -f "$0")")
# your own folders and upload target live in .env, which is not in git
set -a; . "$STACK/.env"; set +a
: "${MUSIC_DIR:?set it in .env}" "${BACKUP_REMOTE:?set it in .env}"
OUT=${BACKUP_DIR:-$HOME/backups/sound-non-cloud}
REMOTE=$BACKUP_REMOTE
F="$OUT/sound-non-cloud-$(date +%F).tar"
[ -d "$MUSIC_DIR" ] || { echo "$(date -Is) FAIL music folder missing"; exit 1; }
mkdir -p "$OUT"
# audio is already compressed, so no gzip; tar exit 1 only means a file changed while reading
# .env holds the SoundCloud token, so it stays out
tar -cf "$F" --exclude='*.part' --exclude='.env' --exclude='pylib' -C / "${STACK#/}" "${MUSIC_DIR#/}" || [ $? -eq 1 ]
tar -tf "$F" >/dev/null
rclone copy "$F" "$REMOTE"
# prune only after the new copy is safely uploaded
find "$OUT" -name 'sound-non-cloud-*.tar' -mtime +90 -delete
rclone delete "$REMOTE" --min-age 90d --include 'sound-non-cloud-*.tar'
echo "$(date -Is) ok $F $(du -h "$F" | cut -f1)"
