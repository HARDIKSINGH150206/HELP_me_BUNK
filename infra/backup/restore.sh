#!/usr/bin/env bash
# Restore a backup made by backup.sh into the production Postgres (P8-07; A-81).
# Run on the server from the repo checkout:
#   infra/backup/restore.sh /srv/helpmebunk/backups/helpmebunk-<time>.dump
# Stops the app services first so nothing writes during the restore, replaces the
# database's contents with the dump, then starts them again.
set -euo pipefail
DUMP="${1:?usage: infra/backup/restore.sh <dump file>}"
ENV_FILE="${ENV_FILE:-/srv/helpmebunk/.env}"
# The compose files in use; on your own computer (docs/DEPLOY-LOCAL.md) add the staging
# and local ones, e.g. COMPOSE_FILES="-f infra/docker-compose.prod.yml -f ...local.yml".
read -r -a FILES <<<"${COMPOSE_FILES:--f infra/docker-compose.prod.yml}"
C=(docker compose "${FILES[@]}" --env-file "$ENV_FILE")
[ -f "$DUMP" ] || { echo "no such file: $DUMP" >&2; exit 1; }

read -r -p "Replace the production database with $(basename "$DUMP")? Type RESTORE: " ok
[ "$ok" = "RESTORE" ] || { echo "cancelled"; exit 1; }

"${C[@]}" stop nginx api worker-erp worker-bot scheduler
"${C[@]}" exec -T postgres sh -c 'pg_restore --clean --if-exists --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$DUMP"
"${C[@]}" start api worker-erp worker-bot scheduler nginx
echo "restored $(basename "$DUMP"); check /api/v1/ready and /admin"
