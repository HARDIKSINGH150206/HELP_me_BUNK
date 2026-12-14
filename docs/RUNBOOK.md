# Runbook

Operator steps that need an account, a server or a decision, not code. Keep it short and current.

## Monitoring (ARCHITECTURE §15)

### Uptime monitor
Any external uptime service works (for example UptimeRobot or Better Stack, free tiers):

1. Add an HTTP(S) monitor for `https://<your domain>/api/v1/health`, every **1 minute**.
2. Expect status 200 and the body `{"status":"ok"}`.
3. Send its alerts to your email and, if the service supports it, Telegram.

`/api/v1/health` answers without the database, so it shows whether the api and Nginx are
up. `/api/v1/ready` also checks Postgres and Redis; the bot's admin alerts below cover those
failing for 3 minutes.

### Sentry (A-78)
1. Create one Sentry project for the backend and one for the web (free tier is enough).
2. Put the backend DSN in `SENTRY_DSN_API` (all backend processes read it; it is required
   outside dev) and the web DSN in `SENTRY_DSN_WEB`, passed to the web build as
   `VITE_SENTRY_DSN`.
3. In each Sentry project, keep "Data Scrubbing" and "Use Default Scrubbers" on. The app
   already sends no messages, bodies, cookies, query strings or student data; Sentry's own
   scrubbing is a second net.

### Admin alerts through the bot (A-79)
1. Open Telegram, message `@userinfobot`, and copy your numeric id.
2. Send any message to your bot once, so it may message you back.
3. Set `ADMIN_TELEGRAM_CHAT_ID=<that id>` for worker-bot and restart it.

You then get a message, at most once an hour per kind, when: sync failures pass 20% in 15
minutes, the ERP circuit breaker opens, more than 200 jobs are waiting, the ERP changes its
data format, or the database fails readiness for 3 minutes. Details and counts are on
`/admin`. Empty `ADMIN_TELEGRAM_CHAT_ID` turns alerts off.

## After each deploy (ARCHITECTURE §14)
- Telegram webhook: `python -m scripts.telegram_webhook` in the api container (`ARGS=info`
  to check it).
- Give an account the admin page: `python -m scripts.make_admin <username>` in the api
  container (`--revoke` to undo).
