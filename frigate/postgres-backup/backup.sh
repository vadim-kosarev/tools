#!/bin/bash
# Full pg_dumpall -> gzip. Written to a .tmp file and renamed only on success, so a failed or
# interrupted dump never leaves a broken frigate-*.sql.gz that would push a good one out of retention.
set -eo pipefail

KEEP_LAST="${KEEP_LAST:-3}"
BACKUP_DIR=/backups
ARCHIVE_NAME="frigate-$(date +%Y%m%d).sql.gz"
TMP_FILE="$BACKUP_DIR/$ARCHIVE_NAME.tmp"

echo "$(date -Iseconds) starting pg_dumpall backup -> $ARCHIVE_NAME"

trap 'rm -f "$TMP_FILE"' EXIT
pg_dumpall -h "$POSTGRES_HOST" -U "$POSTGRES_USER" | gzip -9 > "$TMP_FILE"
gzip -t "$TMP_FILE"
mv -f "$TMP_FILE" "$BACKUP_DIR/$ARCHIVE_NAME"

# Keep only the KEEP_LAST newest archives (by name: the date is in it).
ls -1 "$BACKUP_DIR"/frigate-*.sql.gz | sort -r | tail -n +"$((KEEP_LAST + 1))" | xargs -r rm -v

echo "$(date -Iseconds) backup done: $(ls -la "$BACKUP_DIR/$ARCHIVE_NAME")"
