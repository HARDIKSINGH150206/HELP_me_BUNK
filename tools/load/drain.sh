#!/usr/bin/env bash
# PERF-03 / PERF-04: wait for the seeded students' sync jobs to finish, then report
# how they ended, their durations, and the mock ERP's maximum concurrent requests.
# Usage: tools/load/drain.sh [compose project]   (default: hmb-load)
set -euo pipefail
PROJECT="${1:-hmb-load}"
COMPOSE=(docker compose -p "$PROJECT" -f infra/docker-compose.yml --env-file .env)
psql() { "${COMPOSE[@]}" exec -T postgres psql -U "${POSTGRES_USER:-helpmebunk}" -d "${POSTGRES_DB:-helpmebunk}" -tAc "$1"; }
JOBS="FROM sync_jobs j JOIN users u ON u.id = j.user_id WHERE u.username LIKE 'load\_%' AND j.kind = 'sync'"

start=$(date +%s)
while :; do
  pending=$(psql "SELECT count(*) $JOBS AND j.status IN ('queued','running')")
  echo "$(( $(date +%s) - start ))s: $pending jobs still queued or running"
  [ "$pending" = "0" ] && break
  sleep 10
done

echo "--- outcome"
psql "SELECT j.status, coalesce(j.error_code,'-'), count(*) $JOBS GROUP BY 1, 2 ORDER BY 3 DESC"
echo "--- seconds from request to result (PERF-03 is p95 < 60 s for a single sync)"
psql "SELECT 'p50 ' || round(percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM j.finished_at - j.created_at))::numeric, 1),
             'p95 ' || round(percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM j.finished_at - j.created_at))::numeric, 1),
             'max ' || round(max(extract(epoch FROM j.finished_at - j.created_at))::numeric, 1),
             'run p95 ' || round(percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM j.finished_at - j.started_at))::numeric, 2)
      $JOBS AND j.finished_at IS NOT NULL"
echo "--- mock ERP (PERF-04: max_concurrent must be <= 5)"
curl -s http://127.0.0.1:8100/__admin/stats | python3 -c 'import json,sys; s=json.load(sys.stdin); print("max_concurrent", s["max_concurrent"], "| in_flight", s["in_flight"])'
