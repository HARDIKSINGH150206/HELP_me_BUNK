#!/bin/sh
# Nightly Postgres backup (A-81; P8-07). Runs in the `backup` service of
# infra/docker-compose.prod.yml with PGHOST/PGUSER/PGPASSWORD/PGDATABASE set.
#   sh backup.sh          one backup now
#   sh backup.sh --loop   one backup every night at 02:30 (TZ), forever
# Writes /backups/helpmebunk-<UTC time>.dump (pg_dump custom format, compressed),
# checks it can be read, and deletes dumps older than KEEP_DAYS (default 14).
set -eu
KEEP_DAYS="${KEEP_DAYS:-14}"

backup_once() {
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  tmp="/backups/.helpmebunk-$stamp.dump.partial"
  out="/backups/helpmebunk-$stamp.dump"
  pg_dump --format=custom --compress=6 --no-owner --file="$tmp"
  pg_restore --list "$tmp" >/dev/null   # a dump that can't be read is not a backup
  mv "$tmp" "$out"
  find /backups -name 'helpmebunk-*.dump' -mtime +"$KEEP_DAYS" -delete
  echo "backup ok: $out ($(du -h "$out" | cut -f1))"
}

if [ "${1:-}" != "--loop" ]; then
  backup_once
  exit 0
fi
while :; do
  now=$(date +%s)
  next=$(date -d "$(date +%Y-%m-%d) 02:30" +%s 2>/dev/null || date -D '%Y-%m-%d %H:%M' -d "$(date +%Y-%m-%d) 02:30" +%s)
  [ "$next" -le "$now" ] && next=$((next + 86400))
  sleep $((next - now))
  backup_once || echo "backup FAILED" >&2
done
