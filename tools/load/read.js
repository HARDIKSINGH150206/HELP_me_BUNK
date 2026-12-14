// PERF-01: read endpoints p95 < 300 ms at 200 concurrent users. Each user opens the
// dashboard (attendance + today), then a subject's semester outlook, then /me.
import http from "k6/http";
import { check, sleep } from "k6";
import { SharedArray } from "k6/data";

const sessions = new SharedArray("sessions", () => JSON.parse(open("./sessions.json")));
const BASE = __ENV.BASE_URL || "http://localhost:8000";
const VUS = Number(__ENV.VUS || 200);

export const options = {
  scenarios: {
    readers: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "30s", target: VUS },
        { duration: __ENV.HOLD || "2m", target: VUS },
        { duration: "15s", target: 0 },
      ],
    },
  },
  thresholds: {
    "http_req_duration{kind:read}": ["p(95)<300"], // PERF-01
    http_req_failed: ["rate<0.01"],
    // One line per endpoint in the summary, to see which one is slow.
    "http_req_duration{name:GET /api/v1/attendance}": ["p(95)<60000"],
    "http_req_duration{name:GET /api/v1/calendar/today}": ["p(95)<60000"],
    "http_req_duration{name:GET /api/v1/attendance/semester}": ["p(95)<60000"],
    "http_req_duration{name:GET /api/v1/me}": ["p(95)<60000"],
  },
};

const READS = [
  "/api/v1/attendance",
  "/api/v1/calendar/today",
  "/api/v1/attendance/semester",
  "/api/v1/me",
];

export default function () {
  const s = sessions[(__VU - 1) % sessions.length];
  for (const path of READS) {
    const res = http.get(`${BASE}${path}`, {
      headers: { Cookie: s.cookie },
      tags: { name: `GET ${path}`, kind: "read" },
    });
    check(res, { "200": (r) => r.status === 200 });
  }
  sleep(1 + Math.random() * 2); // a person reading the page
}
