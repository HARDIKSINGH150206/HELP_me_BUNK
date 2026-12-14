# Load test results

Requirements: SRS PERF-01…04. Scripts and how to run them: `tools/load/README.md`.

## 14 Dec 2026: local rehearsal (P8-05)

Not the final run: P8-05 asks for staging, which waits on hosting (D-05). This ran on the
owner's laptop with Docker, against the mock ERP, with the API limited to **2 CPUs** and
started with the **production command** (`uvicorn --workers 2`, no `--reload`), to match
the suggested 2 vCPU VPS. Postgres, Redis and the workers were not CPU-limited. The mock
ERP answers at once, so ERP latency isn't included; on the real ERP each sync takes longer,
but the concurrency limit is the same.

| Requirement | Target | Result | |
| --- | --- | --- | --- |
| PERF-01 read p95 at 200 concurrent users | < 300 ms | **28 ms** (0 errors, 4 endpoints each ≈ 25–31 ms) | ✅ |
| PERF-03 one manual sync, healthy ERP | < 60 s p95 | **0.5 s** (10 runs, max 0.51 s, mock ERP) | ✅ |
| PERF-04 burst of 1,000 syncs | ERP concurrency never > 5 | **max 5**; all 1,000 succeeded; drained in 91 s | ✅ |
| PERF-02 bot reply p95 < 3 s | — | not measured here (needs worker timing logs, P8-03) | — |

### How much traffic before it slows down

Each simulated user loads 4 API pages, then pauses 1–3 s, over and over. That is far more
than a real student, who opens the app a few times a day.

| Concurrent users | Requests/s | Read p95 | Errors |
| --- | --- | --- | --- |
| 200 | ~260 | 28 ms | 0 |
| 300 | ~400 | 220 ms | 0 |
| 500 | ~410 | 810 ms | 0 |
| 1,000 | ~440 | 1.95 s | 0 |

The 2-CPU API tops out at about **400–440 requests per second**. Up to about **300 users
reading at the same moment** stays under the 300 ms target; beyond that it slows down but
nothing fails. For comparison, the PRD expects about 300 students *a week*.

### Findings

1. **Measure with the production command.** The dev `api` service (one process, `--reload`)
   gave p95 330 ms at 200 users, failing PERF-01; the production command gave 28 ms.
2. **The sync queue drains at 10 jobs/s** whatever the ERP's speed: Arq checks for new jobs
   every 0.5 s (`poll_delay`) and runs 5 at a time. A burst of 1,000 waits up to 95 s even
   though each job runs in 0.12 s. Fine for this scale (36,000 syncs an hour); lowering
   worker-erp's `poll_delay` would raise it without changing the ERP concurrency limit.
3. **`POST /sync` under a 1,000-request burst** took up to 6 s on the dev API process (all
   accepted). Not re-measured on the production command.
4. **Next scale step** if needed: a second API worker process or a bigger VPS; the read path
   is CPU-bound in the API, not in Postgres.
