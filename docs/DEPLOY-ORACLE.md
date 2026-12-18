# Deploying on Oracle Cloud Always Free

Step by step, from an empty Oracle account to HELP-me-BUNK running at
`https://<name>.duckdns.org` (decision A-81). Do the steps in order. Everything after
step 3 happens on the server over SSH.

**Never paste a secret into a chat, an issue or a commit.** Secrets go only into
`/srv/helpmebunk/.env` on the server.

## What you need first

| Item | Where | Notes |
| --- | --- | --- |
| Oracle Cloud account | oracle.com/cloud/free | Needs a card to verify; the free tier isn't charged |
| DuckDNS subdomain | duckdns.org | Sign in with GitHub or Google, pick a name |
| Telegram bot | @BotFather → `/newbot` | Keep the token secret |
| Gmail account for the app | a new Gmail | Turn on 2-Step Verification, then create an **App password** |
| Sentry account (free) | sentry.io | **Required**: the app refuses to start in staging or production without `SENTRY_DSN_API` (SEC-01) |
| Your Telegram chat id | @userinfobot | For admin alerts |
| An SSH key on your laptop | `ssh-keygen -t ed25519` | To log in to the server |

## 1. Oracle account

1. Sign up. Choose **India South (Hyderabad)** or **India West (Mumbai)** as the
   **home region**. It can't be changed later, and Always Free resources live there.
2. Upgrade the account to **Pay As You Go** (Billing → Upgrade). Usage within the
   Always Free limits stays free, and idle machines are no longer reclaimed.
3. Create a **budget alert** at ₹0 (Billing → Budgets), so any charge emails you at once.

## 2. Create the server

Compute → Instances → **Create instance**:

- **Image:** Canonical **Ubuntu 24.04** (the aarch64 build).
- **Shape:** Ampere → **VM.Standard.A1.Flex**, **2 OCPUs, 12 GB memory** (the Always
  Free allowance as of mid-2026; check the console's "Always Free-eligible" label).
- **Networking:** keep the default VCN and **assign a public IPv4 address**.
- **SSH key:** paste your laptop's public key (`~/.ssh/id_ed25519.pub`).
- **Boot volume:** the default 50 GB is enough (Always Free allows up to 200 GB).

If it says *out of capacity*, try again later or pick another availability domain.

Then make the IP permanent: instance → Attached VNICs → the VNIC → IPv4 Addresses →
edit → **Reserved public IP**. Note the IP.

## 3. Open ports 80 and 443

Two firewalls must allow web traffic:

1. **Oracle's:** Networking → Virtual Cloud Networks → your VCN → Security Lists →
   Default → **Add ingress rules**: source `0.0.0.0/0`, TCP, destination ports `80` and
   `443`.
2. **Ubuntu's** (Oracle's Ubuntu images allow only SSH by default). On the server:

   ```bash
   ssh ubuntu@<server IP>
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo netfilter-persistent save
   ```

## 4. Point the name at the server

On duckdns.org, enter the server's IP for your subdomain and click **update ip**.
Check from your laptop: `ping <name>.duckdns.org` should show the server IP.

## 5. Install Docker

```bash
sudo apt-get update && sudo apt-get -y upgrade
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
exit   # log in again so the group applies
ssh ubuntu@<server IP>
docker run --rm hello-world
```

## 6. Get the code

The repository is private, so give the server a **read-only deploy key**:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/github_deploy -N "" -C "helpmebunk-server"
cat ~/.ssh/github_deploy.pub
```

On GitHub: repo → Settings → Deploy keys → **Add deploy key**, paste it, leave
"Allow write access" **off**. Then:

```bash
cat >> ~/.ssh/config <<'CFG'
Host github.com
  IdentityFile ~/.ssh/github_deploy
CFG
sudo mkdir -p /srv/helpmebunk/backups && sudo chown -R ubuntu:ubuntu /srv/helpmebunk
git clone git@github.com:HARDIKSINGH150206/HELP_me_BUNK.git /srv/helpmebunk/app
cd /srv/helpmebunk/app
```

## 7. Settings (`/srv/helpmebunk/.env`)

Create the file with `nano /srv/helpmebunk/.env`, fill it in, then `chmod 600` it.
Generate each random value with `openssl rand -base64 48 | tr -d '\n/+='`.

```bash
# Start as staging (mock ERP); switch to production in step 11.
APP_ENV=staging
DOMAIN=<name>.duckdns.org

POSTGRES_USER=helpmebunk
POSTGRES_DB=helpmebunk
POSTGRES_PASSWORD=<random>
BACKUP_DIR=/srv/helpmebunk/backups

SESSION_SECRET=<random, at least 32 characters>
AUDIT_IP_SALT=<random>
ERP_SEAL_PUBLIC_KEY=<from step 8>
ERP_SEAL_PRIVATE_KEY=<from step 8>

TELEGRAM_BOT_TOKEN=<from @BotFather>
TELEGRAM_WEBHOOK_SECRET=<random>
TELEGRAM_BOT_USERNAME=<bot username, without @>
ADMIN_TELEGRAM_CHAT_ID=<your id from @userinfobot>

# D-01: stored (A-81)
ERP_CREDENTIAL_MODE=stored
# Staging: the mock ERP. Production: the real hosts from docs/ERP-CONTRACT.md §1.
ERP_AUTH_URL=http://mock-erp:8100
ERP_API_URL=http://mock-erp:8100
# The ERP token's measured lifetime minus 5 minutes (P1-06). 3300 suits the mock.
ERP_TOKEN_TTL_SECONDS=3300

# Gmail (D-06): the app address with @ written as %40, and the 16-letter app password
# without spaces.
SMTP_URL=smtp+starttls://<address>%40gmail.com:<app password>@smtp.gmail.com:587
MAIL_FROM=<address>@gmail.com

SENTRY_DSN_API=<backend project DSN>
SENTRY_DSN_WEB=<web project DSN, or empty>
SENTRY_CONNECT_SRC=<the web DSN's ingest host, e.g. https://o123.ingest.sentry.io, or empty>
```

## 8. Build, and make the ERP keys

```bash
cd /srv/helpmebunk/app
C="docker compose -f infra/docker-compose.prod.yml -f infra/docker-compose.staging.yml --env-file /srv/helpmebunk/.env"
$C build                                       # a few minutes the first time (ARM)
docker run --rm helpmebunk-backend:local python -m scripts.keys
```

Copy the two printed lines into `.env` (`ERP_SEAL_PUBLIC_KEY`, `ERP_SEAL_PRIVATE_KEY`).
Keep a copy of the private key somewhere safe and offline: in stored mode, losing it
means every student must link their ERP again.

## 9. First HTTPS certificate, then start

```bash
$C run --rm -p 80:80 --entrypoint certbot certbot certonly --standalone \
  -d <name>.duckdns.org --email <your email> --agree-tos --no-eff-email
$C up -d postgres redis
$C run --rm api alembic upgrade head
$C up -d
$C ps                                          # everything "running" or "healthy"
curl -s https://<name>.duckdns.org/api/v1/ready
```

## 10. Telegram, admin, checks

```bash
$C exec api python -m scripts.telegram_webhook            # registers the webhook
$C exec api python -m scripts.telegram_webhook info
```

Open `https://<name>.duckdns.org`, register your own account, link the **mock** ERP
(username `test0001`, password `mock-password`), connect Telegram, try `/status`. Then:

```bash
$C exec api python -m scripts.make_admin <your username>
```

and open `/admin`. On staging you can also run the final load test (P8-05,
`tools/load/README.md`) and the restore drill below (P8-07).

## 11. Switch to production (the real ERP)

Only after college approval (D-02) and the smoke test with your own ERP account
(P9-02). In `.env`: `APP_ENV=production`, the real `ERP_AUTH_URL` / `ERP_API_URL`, and
the measured `ERP_TOKEN_TTL_SECONDS`. Staging data is synthetic, so start production
with an empty database:

```bash
C="docker compose -f infra/docker-compose.prod.yml --env-file /srv/helpmebunk/.env"
docker compose -f infra/docker-compose.prod.yml -f infra/docker-compose.staging.yml \
  --env-file /srv/helpmebunk/.env down -v        # removes staging's data
$C up -d postgres redis && $C run --rm api alembic upgrade head && $C up -d
$C exec api python -m scripts.telegram_webhook
```

Register again and make yourself admin again.

## Updating to a new version

```bash
cd /srv/helpmebunk/app && git pull
$C build && $C run --rm api alembic upgrade head && $C up -d
```

## Backups (A-81, P8-07)

The `backup` service dumps the database every night at 02:30 IST into
`/srv/helpmebunk/backups` and keeps 14 days. Take one now with
`$C exec backup sh /backup.sh`.

**Copy them off the server** at least weekly, because a backup on the same disk
doesn't survive losing the server. The simplest way, from your laptop:

```bash
scp ubuntu@<server IP>:/srv/helpmebunk/backups/*.dump ~/helpmebunk-backups/
```

**Restore drill** (do it once on staging; it replaces the database):

```bash
infra/backup/restore.sh /srv/helpmebunk/backups/helpmebunk-<time>.dump
```

## Monitoring

See `docs/RUNBOOK.md`: the uptime monitor (free plans check every 5 minutes), Sentry,
and admin alerts. Reload Nginx weekly for renewed certificates:
`0 4 * * 1 cd /srv/helpmebunk/app && <the $C command> exec nginx nginx -s reload`
in `crontab -e`.
