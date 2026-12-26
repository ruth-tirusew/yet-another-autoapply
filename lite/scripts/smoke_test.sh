#!/usr/bin/env bash
# Smoke test for a deployed lite app.
#
#   APP_URL=https://YOUR-APP.vercel.app ADMIN_TOKEN=... [CRON_SECRET=...] scripts/smoke_test.sh
#
# Read-only by default. Set RUN_CRAWL=1 to also trigger a real crawl through the cron endpoint,
# and TEST_DIGEST=1 to preview the email digest (dry run: nothing is sent or remembered).

set -u

: "${APP_URL:?set APP_URL, e.g. https://YOUR-APP.vercel.app}"
: "${ADMIN_TOKEN:?set ADMIN_TOKEN}"
APP_URL="${APP_URL%/}"

pass=0
fail=0

ok()   { printf '  \033[32mPASS\033[0m %s\n' "$1"; pass=$((pass + 1)); }
bad()  { printf '  \033[31mFAIL\033[0m %s\n' "$1"; fail=$((fail + 1)); }
skip() { printf '  \033[33mSKIP\033[0m %s\n' "$1"; }

# request METHOD PATH [AUTH_TOKEN]  ->  sets $status and $body
request() {
  local method=$1 path=$2 token=${3:-}
  local args=(-sS -m 300 -X "$method" -w $'\n%{http_code}')
  [ -n "$token" ] && args+=(-H "Authorization: Bearer $token")
  local out
  out=$(curl "${args[@]}" "$APP_URL$path" 2>&1) || { status=000; body=$out; return; }
  status=${out##*$'\n'}
  body=${out%$'\n'*}
}

expect() {  # expect LABEL WANTED_STATUS
  if [ "$status" = "$2" ]; then ok "$1 ($status)"; else bad "$1: wanted $2, got $status: ${body:0:200}"; fi
}

echo "Testing $APP_URL"

echo "Health"
request GET /api/health
expect "GET /api/health" 200

echo "Auth is enforced"
request GET /api/stats
if [ "$status" = 401 ] || [ "$status" = 403 ]; then ok "stats without a token is rejected ($status)"; else bad "stats without a token: wanted 401/403, got $status"; fi
request GET /api/stats wrong-token
if [ "$status" = 401 ] || [ "$status" = 403 ]; then ok "stats with a wrong token is rejected ($status)"; else bad "stats with a wrong token: wanted 401/403, got $status"; fi

echo "Database and catalog"
request GET /api/stats "$ADMIN_TOKEN"
expect "GET /api/stats with ADMIN_TOKEN" 200
[ "$status" = 200 ] && echo "       ${body:0:300}"

echo "Ranked jobs"
request GET "/api/jobs?limit=3" "$ADMIN_TOKEN"
expect "GET /api/jobs" 200
if [ "$status" = 200 ]; then
  if command -v jq >/dev/null 2>&1; then
    echo "       $(printf '%s' "$body" | jq -c 'if type=="array" then length else (.jobs // .items // . | if type=="array" then length else . end) end' 2>/dev/null) result(s)"
  else
    echo "       ${body:0:200}"
  fi
fi

echo "Cron endpoint"
request GET /api/cron/crawl
if [ "$status" = 401 ] || [ "$status" = 403 ]; then ok "cron without a secret is rejected ($status)"; else bad "cron without a secret: wanted 401/403, got $status (is the endpoint open?)"; fi

if [ "${RUN_CRAWL:-0}" = 1 ]; then
  if [ -n "${CRON_SECRET:-}" ]; then
    echo "  (running a real crawl with CRON_SECRET; this can take a few minutes)"
    request GET /api/cron/crawl "$CRON_SECRET"
    expect "cron with CRON_SECRET" 200
    [ "$status" = 200 ] && echo "       ${body:0:400}"
  else
    skip "RUN_CRAWL=1 but CRON_SECRET is not set"
  fi
else
  skip "real crawl (set RUN_CRAWL=1 and CRON_SECRET to run it)"
fi

if [ "${TEST_DIGEST:-0}" = 1 ]; then
  echo "Email digest (dry run)"
  request POST "/api/digest?dry_run=true" "$ADMIN_TOKEN"
  expect "POST /api/digest?dry_run=true" 200
  [ "$status" = 200 ] && echo "       ${body:0:400}"
else
  skip "digest preview (set TEST_DIGEST=1)"
fi

echo
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
