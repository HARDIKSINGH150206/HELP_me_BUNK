// PERF-04: a burst of sync requests, one per seeded student, all at once. The ERP
// worker must drain them without the mock ERP ever seeing more than 5 concurrent
// requests (ERP_MAX_CONCURRENCY). Check that afterwards with drain.sh.
import http from "k6/http";
import { check } from "k6";
import { SharedArray } from "k6/data";

const sessions = new SharedArray("sessions", () => JSON.parse(open("./sessions.json")));
const BASE = __ENV.BASE_URL || "http://localhost:8000";
const ORIGIN = __ENV.ORIGIN || "http://localhost:5173";

export const options = {
  scenarios: {
    burst: {
      executor: "per-vu-iterations",
      vus: sessions.length,
      iterations: 1,
      maxDuration: "2m",
    },
  },
  thresholds: { checks: ["rate==1"] },
};

export default function () {
  const s = sessions[__VU - 1];
  const res = http.post(`${BASE}/api/v1/sync`, null, {
    headers: { Cookie: s.cookie, Origin: ORIGIN },
    tags: { name: "POST /sync" },
  });
  check(res, { "sync accepted (202)": (r) => r.status === 202 });
}
