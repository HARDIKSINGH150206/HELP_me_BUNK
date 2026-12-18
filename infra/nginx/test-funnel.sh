#!/usr/bin/env bash
# Checks the Tailscale Funnel variant of the Nginx config (A-82): the visitor's address
# comes from the PROXY protocol header, a spoofed X-Forwarded-For is ignored, a
# connection without the header is refused, and limits apply per visitor.
#   infra/nginx/test-funnel.sh      (from the repo root)
set -euo pipefail
NAME=hmb-funnel-test
NET=$NAME-net
cleanup() { docker rm -f "$NAME" "$NAME-api" >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true; }
trap cleanup EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "ok: $*"; }
P=(--haproxy-protocol --haproxy-clientip)

docker build -q -f infra/nginx/Dockerfile -t "$NAME" . >/dev/null
docker network create "$NET" >/dev/null
docker run -d --name "$NAME-api" --network "$NET" --network-alias api python:3.12-alpine python -c '
import json, http.server
class H(http.server.BaseHTTPRequestHandler):
    def _go(self):
        n = int(self.headers.get("content-length") or 0); self.rfile.read(n)
        b = json.dumps({"path": self.path, "xff": self.headers.get("x-forwarded-for")}).encode()
        self.send_response(200); self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
    do_GET = do_POST = _go
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()' >/dev/null
docker run -d --name "$NAME" --network "$NET" -e DOMAIN=box.example.ts.net \
  --read-only --tmpfs /tmp --tmpfs /etc/nginx/conf.d:uid=101,gid=101 \
  -v "$PWD/infra/nginx/funnel/app.conf.template:/etc/nginx/templates/app.conf.template:ro" \
  -p 127.0.0.1:18088:8080 "$NAME" >/dev/null
for _ in $(seq 30); do curl -s -o /dev/null "${P[@]}" 192.0.2.1 http://127.0.0.1:18088/ && break; sleep 1; done

out=$(curl -s "${P[@]}" 203.0.113.9 http://127.0.0.1:18088/api/v1/health -H 'X-Forwarded-For: 6.6.6.6')
grep -q '"xff": "203.0.113.9"' <<<"$out" || fail "real IP: $out"
pass "the api sees the visitor's address from the PROXY header, not X-Forwarded-For"

code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:18088/ || true)
[[ "$code" == 000 ]] || fail "a request without the PROXY header was answered: $code"
pass "connections without the PROXY header are refused"

hdrs=$(curl -s -D - -o /dev/null "${P[@]}" 203.0.113.9 http://127.0.0.1:18088/dashboard)
grep -qi '^strict-transport-security: max-age=31536000' <<<"$hdrs" || fail "HSTS"
grep -qi "^content-security-policy: default-src 'self'" <<<"$hdrs" || fail "CSP"
grep -qiE $'^HTTP/1.1 200' <<<"$hdrs" || fail "SPA route"
pass "SEC-03 headers and SPA routing"

codes=""
for _ in $(seq 25); do
  codes+=$(curl -s -o /dev/null -w '%{http_code} ' "${P[@]}" 203.0.113.9 -X POST http://127.0.0.1:18088/api/v1/auth/login -d '{}')
done
grep -q 429 <<<"$codes" || fail "login never limited"
b=$(curl -s -o /dev/null -w '%{http_code}' "${P[@]}" 198.51.100.4 -X POST http://127.0.0.1:18088/api/v1/auth/login -d '{}')
[[ "$b" == 200 ]] || fail "another visitor was limited too: $b"
pass "AUTH-07 login limit applies per visitor"

echo "all Funnel checks passed"
