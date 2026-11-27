#!/bin/sh
# Ежедневный бэкап БД. Старые копии (старше 14 дней) удаляются.
while true; do
  f="/backups/myuzum-$(date +%Y%m%d-%H%M).sql.gz"
  if pg_dump -h db -U myuzum myuzum | gzip > "$f"; then
    echo "backup ok: $f"
  else
    echo "backup FAILED"
  fi
  find /backups -name 'myuzum-*.sql.gz' -mtime +14 -delete
  sleep 86400
done
