#!/usr/bin/env bash
# Checks the Nginx image really does what P8-01 asks (A-80), with a self-signed
# certificate and a stub api that echoes what it received. Run from the repo root:
#   infra/nginx/test.sh
set -euo pipefail
NAME=hmb-nginx-test
NET=$NAME-net
TMP=$(mktemp -d)
cleanup() { docker rm -f "$NAME" "$NAME-api" >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true; rm -rf "$TMP"; }
trap cleanup EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "ok: $*"; }

docker build -q -f infra/nginx/Dockerfile -t "$NAME" . >/dev/null
mkdir -p "$TMP/live/localhost"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=localhost" \
  -keyout "$TMP/live/localhost/privkey.pem" -out "$TMP/live/localhost/fullchain.pem" 2>/dev/null
chmod -R a+rX "$TMP"

docker network create "$NET" >/dev/null
# Stub api: answers every path with the headers it got, as JSON.
docker run -d --name "$NAME-api" --network "$NET" --network-alias api python:3.12-alpine \
  python -c '
import json, http.server
class H(http.server.BaseHTTPRequestHandler):
    def _go(self):
        n = int(self.headers.get("content-length") or 0); self.rfile.read(n)
        body = json.dumps({"path": self.path, "xff": self.headers.get("x-forwarded-for")}).encode()
        self.send_response(200); self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)
    do_GET = do_POST = _go
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()' >/dev/null
docker run -d --name "$NAME" --network "$NET" -e DOMAIN=localhost \
  --read-only --tmpfs /tmp --tmpfs /etc/nginx/conf.d:uid=101,gid=101 \
  -v "$TMP:/etc/letsencrypt:ro" -p 127.0.0.1:18080:8080 -p 127.0.0.1:18443:8443 "$NAME" >/dev/null
for _ in $(seq 30); do curl -sk -o /dev/null https://127.0.0.1:18443/ && break; sleep 1; done

check=$(docker exec "$NAME" nginx -t 2>&1) || true
grep -q "syntax is ok" <<<"$check" || { echo "$check"; docker logs "$NAME" 2>&1 | tail -5; fail "nginx -t"; }
pass "nginx -t"

H=$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' http://127.0.0.1:18080/dashboard -H 'Host: localhost')
[[ "$H" == "301 https://localhost/dashboard" ]] || fail "http redirect: $H"
pass "HTTP redirects to HTTPS"

hdrs=$(curl -sk -D - -o "$TMP/index.html" https://127.0.0.1:18443/)
for h in "strict-transport-security: max-age=31536000; includeSubDomains" \
         "x-content-type-options: nosniff" \
         "referrer-policy: strict-origin-when-cross-origin" \
         "x-frame-options: DENY" \
         "content-security-policy: default-src 'self'; script-src 'self'; style-src 'self'"; do
  grep -qi "^$h" <<<"$hdrs" || fail "missing header: $h"
done
grep -qiE $'^server: nginx\r?$' <<<"$hdrs" || fail "server_tokens should hide the version"
pass "SEC-03 headers on the app"

grep -q '<div id="root">' "$TMP/index.html" || fail "index.html not served"
code=$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:18443/subjects/abc)
[[ "$code" == 200 ]] || fail "SPA route: $code"
asset=$(grep -o '/assets/[^"]*\.js' "$TMP/index.html" | head -1)
asset_headers=$(curl -sk -D - -o /dev/null "https://127.0.0.1:18443$asset")
grep -qi 'cache-control: public, max-age=31536000, immutable' <<<"$asset_headers" || fail "asset caching"
pass "SPA routing, index.html and immutable assets"

out=$(curl -sk https://127.0.0.1:18443/api/v1/health -H 'X-Forwarded-For: 6.6.6.6')
grep -q '"path": "/api/v1/health"' <<<"$out" || fail "api proxy: $out"
grep -q '6.6.6.6' <<<"$out" && fail "a spoofed X-Forwarded-For reached the api: $out"
pass "API proxied; the client can't spoof its IP"

codes=""
for _ in $(seq 25); do
  codes+=$(curl -sk -o "$TMP/last" -w '%{http_code} ' -X POST https://127.0.0.1:18443/api/v1/auth/login -d '{}')
done
grep -q 429 <<<"$codes" || fail "login never limited: $codes"
grep -q '"code":"RATE_LIMITED"' "$TMP/last" || fail "429 body: $(cat "$TMP/last")"
pass "AUTH-07 login limit (429 in the API's error shape)"

big=$(head -c 70000 /dev/zero | tr '\0' a)
code=$(curl -sk -o /dev/null -w '%{http_code}' -X POST https://127.0.0.1:18443/api/v1/sync --data "$big")
[[ "$code" == 413 ]] || fail "body size limit: $code"
pass "64 KB body limit"

echo "all Nginx checks passed"
