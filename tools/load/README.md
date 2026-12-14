# Load tests (P8-05; SRS PERF-01…04; ARCHITECTURE §15)

k6 scripts against the app with the **mock ERP**. The real ERP is never load-tested
(CLAUDE.md hard rule 2). Results and how to read them: `docs/LOAD-TEST.md`.

| Script | Checks |
| --- | --- |
| `sync-burst.js` | PERF-04: one `POST /sync` per seeded student, all at once |
| `drain.sh` | PERF-03/04: waits for those jobs, prints outcomes, durations and the mock ERP's `max_concurrent` (must be ≤ 5) |
| `read.js` | PERF-01: `VUS` users (default 200) reading the dashboard, semester and `/me`; p95 < 300 ms |

## Run it locally (a rehearsal; the real numbers come from staging)

```bash
# A separate compose project with its own volumes, in [stored] mode so the ERP
# worker logs in to the mock ERP for every sync. Port 6379 must be free.
export ERP_CREDENTIAL_MODE=stored
C="docker compose -p hmb-load -f infra/docker-compose.yml --env-file .env"
$C up -d --build --wait postgres redis mock-erp api worker-erp worker-bot
$C exec -T api uv run --no-sync alembic upgrade head

# 1000 students with stored mock-ERP links and sessions (dev only; *.json is gitignored)
$C exec -T api uv run --no-sync python -m scripts.load_seed --users 1000 > tools/load/sessions.json

# PERF-04 burst, then drain
curl -s -X POST http://127.0.0.1:8100/__admin/reset
docker run --rm --network host -v "$PWD/tools/load:/load" -w /load grafana/k6 run sync-burst.js
set -a; . ./.env; set +a; tools/load/drain.sh

# PERF-01 against the production command (2 workers, no --reload) on 2 CPUs
$C run -d --name hmb-load-api-prod -p 127.0.0.1:8001:8000 api \
  uv run --no-sync uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 2
docker update --cpus 2 hmb-load-api-prod
docker run --rm --network host -e BASE_URL=http://localhost:8001 \
  -v "$PWD/tools/load:/load" -w /load grafana/k6 run read.js      # VUS=300 HOLD=1m to stress

# Clean up (this project's volumes only)
docker rm -f hmb-load-api-prod; $C down -v
```

Don't measure against the dev `api` service on port 8000: it runs one process with
`--reload`, which is about 10× slower than the production command.

On staging, point `BASE_URL` at the staging origin and seed with the same script
there only if staging runs with `APP_ENV=dev` against the mock ERP.
