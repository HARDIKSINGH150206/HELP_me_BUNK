# Running HELP-me-BUNK on your own computer (Tailscale Funnel)

For testing and a small pilot before a server is chosen (decision A-82). The app runs in
Docker on this computer, and **Tailscale Funnel** gives it a public HTTPS address such
as `https://<computer>.<tailnet>.ts.net` that students and Telegram can reach. There's no
router setup and no domain to buy. Moving to Oracle or Azure later uses the same files
(`docs/DEPLOY-ORACLE.md`).

**The computer must stay on, awake and online** for the app, the bot, the scheduled
syncs and the backups to work. **Never paste a secret into a chat or a commit**:
secrets go only into `~/.helpmebunk/.env`.

## 1. Keep the computer awake

- Settings → Power: **Automatic suspend: Off** (on battery and when plugged in).
- If it's a laptop that you'll close: `sudo nano /etc/systemd/logind.conf`, set
  `HandleLidSwitch=ignore` and `HandleLidSwitchExternalPower=ignore`, then
  `sudo systemctl restart systemd-logind`.
- Keep it plugged in. Docker starts at boot (`sudo systemctl enable docker`), and every
  service restarts by itself after a reboot.

## 2. Tailscale and Funnel

1. Log in: `sudo tailscale up` and open the link it prints (Google, GitHub or Microsoft).
2. In the admin console (login.tailscale.com/admin):
   - **DNS** → enable **MagicDNS** and **HTTPS Certificates**.
   - The first `tailscale funnel` command (step 7) prints a link to allow Funnel for this
     computer; open it and approve.
3. Your app's address: `tailscale status --json | python3 -c "import json,sys; print(json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))"`
   prints something like `mycomputer.tail1234.ts.net`. That's your `DOMAIN`.

## 3. Accounts (all free, no card)

- **Telegram bot:** @BotFather → `/newbot`. Note the username; keep the token secret.
- **Sentry:** sentry.io, create a project (platform: Python). Copy its DSN. The app
  refuses to start in staging or production without it (SEC-01).
- **Your Telegram chat id:** message @userinfobot.
- **The app's Gmail** (D-06): when you've made it, turn on 2-Step Verification and
  create an App password. Until then, password-reset emails won't send (the app still runs).

## 4. Settings (`~/.helpmebunk/.env`)

```bash
mkdir -p ~/.helpmebunk ~/helpmebunk-backups
nano ~/.helpmebunk/.env      # paste the block below and fill it in
chmod 600 ~/.helpmebunk/.env
```

Generate each random value with `openssl rand -base64 48 | tr -d '\n/+='`.

```bash
APP_ENV=staging
DOMAIN=<the ts.net name from step 2>

POSTGRES_USER=helpmebunk
POSTGRES_DB=helpmebunk
POSTGRES_PASSWORD=<random>
BACKUP_DIR=/home/<your user>/helpmebunk-backups

SESSION_SECRET=<random>
AUDIT_IP_SALT=<random>
ERP_SEAL_PUBLIC_KEY=<from step 5>
ERP_SEAL_PRIVATE_KEY=<from step 5>

TELEGRAM_BOT_TOKEN=<from @BotFather>
TELEGRAM_WEBHOOK_SECRET=<random>
TELEGRAM_BOT_USERNAME=<bot username, without @>
ADMIN_TELEGRAM_CHAT_ID=<your id>

ERP_CREDENTIAL_MODE=stored
ERP_AUTH_URL=http://mock-erp:8100
ERP_API_URL=http://mock-erp:8100
ERP_TOKEN_TTL_SECONDS=3300

# Until the app's Gmail exists, any well-formed address; resets won't send.
SMTP_URL=smtp+starttls://pending%40example.com:pending@smtp.gmail.com:587
MAIL_FROM=pending@example.com
# Later (D-06): smtp+starttls://<address>%40gmail.com:<app password>@smtp.gmail.com:587

SENTRY_DSN_API=<your Sentry DSN>
SENTRY_DSN_WEB=
SENTRY_CONNECT_SRC=
```

## 5. Build, keys, start

From the repo folder:

```bash
C="docker compose -f infra/docker-compose.prod.yml -f infra/docker-compose.staging.yml -f infra/docker-compose.local.yml --env-file $HOME/.helpmebunk/.env"
$C build
docker run --rm helpmebunk-backend:local python -m scripts.keys
```

Put the two printed keys into `.env`, and keep a copy of the private key somewhere safe
and offline. Then:

```bash
$C up -d postgres redis
$C run --rm api alembic upgrade head
$C up -d
$C ps
```

## 6. Check it locally

`curl -s --haproxy-protocol http://127.0.0.1:8088/api/v1/ready` should print
`{"status":"ready",...}` (the port only answers Tailscale-style connections, hence the flag).

## 7. Go public

```bash
sudo tailscale funnel --bg --tls-terminated-tcp=443 --proxy-protocol=2 tcp://127.0.0.1:8088
tailscale funnel status
```

Open `https://<DOMAIN>` on your phone (mobile data, to be sure it works from outside).

## 8. Telegram and admin

```bash
$C exec api python -m scripts.telegram_webhook
$C exec api python -m scripts.telegram_webhook info
```

Register on the site, link the **mock ERP** (`test0001` / `mock-password`), connect
Telegram, send `/status`. Then make yourself admin and open `/admin`:

```bash
$C exec api python -m scripts.make_admin <your username>
```

## Everyday

- **Update:** `git pull && $C build && $C run --rm api alembic upgrade head && $C up -d`
- **Logs:** `$C logs -f --tail 50 api worker-erp worker-bot`
- **Stop public access:** `sudo tailscale funnel reset` (the app keeps running locally).
- **Stop everything:** `$C down` (data stays). `$C down -v` deletes the database.
- **Backups:** every night at 02:30 into `~/helpmebunk-backups`, kept 14 days. Copy them
  to another disk or cloud drive now and then. Restore:
  `ENV_FILE=~/.helpmebunk/.env COMPOSE_FILES="-f infra/docker-compose.prod.yml -f infra/docker-compose.staging.yml -f infra/docker-compose.local.yml" infra/backup/restore.sh ~/helpmebunk-backups/<file>.dump`.

## The real ERP

Staging uses the mock ERP. Connecting the real one waits for college approval (D-02),
the ERP probe (P1-05/P1-06, which gives `ERP_AUTH_URL`, `ERP_API_URL` and the token
lifetime) and a smoke test with your own account (P9-02). Then set `APP_ENV=production`
and the real values in `.env`, drop `-f infra/docker-compose.staging.yml` from `C`, start
from an empty database (`$C down -v` first) and repeat steps 5 and 8.
