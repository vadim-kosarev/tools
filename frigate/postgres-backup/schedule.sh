#!/bin/sh
# Runs backup.sh once on Saturdays (after BACKUP_HOUR, container TZ). Does nothing at container start.
# A restart on Saturday does not duplicate the backup: it is skipped if today's archive already exists.
BACKUP_WEEKDAY=6   # date +%u: 1=Mon .. 6=Sat
BACKUP_HOUR=3

while true; do
  today_archive="/backups/frigate-$(date +%Y%m%d).sql.gz"
  if [ "$(date +%u)" -eq "$BACKUP_WEEKDAY" ] \
     && [ "$(date +%H | sed 's/^0//')" -ge "$BACKUP_HOUR" ] \
     && [ ! -s "$today_archive" ]; then
    bash /backup.sh || echo "$(date -Iseconds) backup FAILED"
  fi
  sleep 600
done
