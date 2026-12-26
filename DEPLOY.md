# CampusOS Production Deployment Guide (Ubuntu 22.04 / 24.04 Server)

CampusOS runs directly on a single **Ubuntu 22.04 / 24.04 LTS** server with no Redis, no separate login queue worker, and no PaaS lock-in (no Render or Vercel required):

- **Caddy** — Automatic Let's Encrypt HTTPS, strict security headers, IP header sanitization, reverse proxy (`/api/*` → `127.0.0.1:8000` with unbuffered SSE; `/*` → `127.0.0.1:3000`). **Only** public ports open are `80` and `443` (plus SSH `22`).
- **FastAPI + Uvicorn** (`campusos-backend.service`) — Async student login & sync API bound to `127.0.0.1:8000` under a non-root `campusos` user.
- **Next.js** (`campusos-frontend.service`) — Production web app bound to `127.0.0.1:3000` under the `campusos` user.
- **PostgreSQL 16** — Local PostgreSQL database bound to `127.0.0.1:5432` (stores synced datasets, encrypted portal cookie jars, failed-login rate limits, and sync locks).
- **Encrypted Daily Backups** (`campusos-backup.timer`) — Runs `scripts/backup.sh` daily at **03:00 IST** (`21:30 UTC`), writing AES-256 encrypted archives to `/var/backups/campusos` with 14-day retention.

Ready-to-use service units and Caddy config live in [`deploy/ubuntu/`](deploy/ubuntu/).

---

## 1. Server Sizing & Location

- **OS:** Ubuntu 22.04 LTS or Ubuntu 24.04 LTS (x86_64 or arm64).
- **Recommended spec:** **2 vCPU / 4 GB RAM / 25 GB+ SSD** (minimum 1 vCPU / 2 GB RAM for small cohorts).
- **Recommended region:** **India** (e.g., Mumbai, Bengaluru, or Chennai) for lowest latency to `ecampus.psgtech.ac.in` and Indian static IP reachability.
- **Domain:** Point an `A` (and optional `AAAA`) DNS record for your domain (e.g., `campusos.example.com`) to the server's public IP before starting Caddy.

---

## 2. Base Ubuntu Setup & Packages

SSH into your Ubuntu server as a sudo user:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y \
  ca-certificates curl git ufw openssl \
  python3 python3-venv python3-pip \
  postgresql postgresql-contrib
```

### Install Node.js 22 & pnpm

```bash
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install -y nodejs
sudo corepack enable
sudo corepack prepare pnpm@latest --activate
```

### Install Caddy (Automatic HTTPS)

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

### Configure Firewall (UFW)

Allow **only** SSH (`22`), HTTP (`80`), and HTTPS (`443`). Never expose `5432`, `8000`, or `3000`.

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status
```

---

## 3. Create Dedicated User & PostgreSQL Database

```bash
sudo useradd --system --create-home --home-dir /opt/campusos --shell /bin/bash campusos
```

Create the local PostgreSQL role and database (generate a strong password with `openssl rand -hex 24`):

```bash
DB_PASS="$(openssl rand -hex 24)"
echo "Save this DB password for backend/.env: ${DB_PASS}"

sudo -u postgres psql <<EOF
CREATE USER campusos WITH PASSWORD '${DB_PASS}';
CREATE DATABASE campusos OWNER campusos;
EOF
```

Verify PostgreSQL listens only on localhost (`listen_addresses = 'localhost'` in `/etc/postgresql/*/main/postgresql.conf`, which is Ubuntu's default).

---

## 4. Clone & Configure CampusOS

```bash
sudo -u campusos git clone <YOUR_REPO_URL> /opt/campusos/app
# Or place the repo directly at /opt/campusos so backend is /opt/campusos/backend
```

The systemd units in `deploy/ubuntu/` assume the repository root is `/opt/campusos` (so `/opt/campusos/backend`, `/opt/campusos/frontend`, `/opt/campusos/scripts`). Adjust paths in the unit files if you clone elsewhere.

### Backend virtualenv, `.env`, and migrations

```bash
sudo -u campusos bash -c '
  cd /opt/campusos/backend
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -e .
  cp .env.example .env
  chmod 600 .env
'
```

Generate fresh production secrets:

```bash
# 1. Fernet ENCRYPTION_KEY
/opt/campusos/backend/.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'

# 2. CSRF_SECRET (>= 32 chars)
openssl rand -hex 32
```

Edit `/opt/campusos/backend/.env` and set production values:

```env
APP_ENV=production
LOG_LEVEL=INFO
LOG_JSON=true
DATABASE_URL=postgresql://campusos:<DB_PASS>@127.0.0.1:5432/campusos
FRONTEND_ORIGIN=https://campusos.example.com
TRUSTED_PROXY_CIDRS=127.0.0.1/32,::1/128
ENCRYPTION_KEY=<GENERATED_FERNET_KEY>
CSRF_SECRET=<GENERATED_HEX_SECRET>
COOKIE_SECURE=true
COOKIE_SAMESITE=lax
PORTAL_VERIFY_TLS=true
DEMO_MODE=NO
```

> **Demo Mode (`DEMO_MODE`):** Defaults to `NO`. Leave `DEMO_MODE=NO` in production so the login page hides the **Try Demo** button and `/api/demo/*` returns HTTP `404`. Set `DEMO_MODE=YES` only on preview/staging instances where you want visitors to click **Try Demo** with invented sample student data (Demo Mode never calls `ecampus.psgtech.ac.in`, never reads or writes PostgreSQL records, labels the UI **Demo**, and blocks all `/admin` access with HTTP `403`).

Run Alembic database migrations:

```bash
sudo -u campusos bash -c '
  cd /opt/campusos/backend
  .venv/bin/alembic upgrade head
'
```

### Verify Portal Reachability & TLS from the Ubuntu Server (Read-Only GET)

Before launching, test a single read-only `GET` (no credentials, no login POST) from the Ubuntu server using the backend's exact TLS context:

```bash
sudo -u campusos bash -c '
  cd /opt/campusos/backend
  .venv/bin/python -c "
import asyncio, time
from app.portal.client import PortalConfig, STUDZONE1_BASE, STUDZONE2_BASE, _new_async_http_client

async def check():
    cfg = PortalConfig()
    for name, url in ((\"studzone1\", STUDZONE1_BASE), (\"studzone2\", STUDZONE2_BASE)):
        c = _new_async_http_client(cfg)
        t0 = time.monotonic()
        try:
            r = await c.get(url)
            print(name, \"HTTP\", r.status_code, f\"{(time.monotonic()-t0)*1000:.0f}ms\", str(r.url))
        finally:
            await c.aclose()

asyncio.run(check())
"
'
```

Both `studzone1` and `studzone2` should print `HTTP 200` (our backend bundles the official cross-signed Sectigo R46 intermediate certificate alongside `certifi`, so TLS verification succeeds strictly with `verify=True` on any Ubuntu release).

> **Note:** If your VPS provider's IP range is ever blocked or timed out by `ecampus.psgtech.ac.in` while your college/home browser works, do **not** bypass it with proxies — pick an Indian VPS region with a dedicated static IP and ask PSG Tech IT / E-Campus administrators to allowlist that IP.

### Build Next.js Frontend

```bash
sudo -u campusos bash -c '
  cd /opt/campusos/frontend
  pnpm install --frozen-lockfile
  pnpm build
'
```

---

## 5. Install systemd Services & Caddy

```bash
# Install systemd units
sudo cp /opt/campusos/deploy/ubuntu/campusos-backend.service /etc/systemd/system/
sudo cp /opt/campusos/deploy/ubuntu/campusos-frontend.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now campusos-backend campusos-frontend

# Install Caddyfile (edit your domain first!)
sudo cp /opt/campusos/deploy/ubuntu/Caddyfile /etc/caddy/Caddyfile
sudo nano /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl enable --now caddy
sudo systemctl reload caddy
```

Verify everything is healthy over HTTPS:

```bash
sudo systemctl status campusos-backend campusos-frontend caddy --no-pager
curl -fsS https://campusos.example.com/api/health/live
curl -fsS https://campusos.example.com/api/health/ready
```

Both health endpoints should return HTTP `200` with `"status": "ok"`.

---

## 6. Create the First Super Admin

CampusOS ships with **no default admin account or password**. Run the one-time interactive bootstrap CLI:

```bash
sudo -u campusos -H bash -c '
  cd /opt/campusos/backend
  .venv/bin/python -m app.cli create-super-admin
'
```

Sign in at `https://campusos.example.com/admin`.

---

## 7. Encrypted Daily Backups & Tested Restore

Configure the daily encrypted backup timer:

```bash
sudo mkdir -p /etc/campusos /var/backups/campusos
sudo chown campusos:campusos /var/backups/campusos
sudo chmod 700 /var/backups/campusos

sudo cp /opt/campusos/deploy/ubuntu/backup.env.example /etc/campusos/backup.env
sudo chown campusos:campusos /etc/campusos/backup.env
sudo chmod 600 /etc/campusos/backup.env
# Generate a 64-char hex BACKUP_ENCRYPTION_KEY (`openssl rand -hex 32`), save an offline copy, and edit /etc/campusos/backup.env
sudo nano /etc/campusos/backup.env

sudo cp /opt/campusos/deploy/ubuntu/campusos-backup.service /etc/systemd/system/
sudo cp /opt/campusos/deploy/ubuntu/campusos-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now campusos-backup.timer
```

Run a manual backup and non-destructive restore verification right away:

```bash
sudo systemctl start campusos-backup.service
sudo ls -lh /var/backups/campusos/

# Verify latest backup against a temporary scratch DB (drops scratch DB on exit)
sudo -u campusos bash -c '
  set -a && source /etc/campusos/backup.env && set +a
  /opt/campusos/scripts/verify_backup.sh
'
```

To restore production from an encrypted archive:

```bash
sudo systemctl stop campusos-backend
sudo -u campusos bash -c '
  set -a && source /etc/campusos/backup.env && set +a
  /opt/campusos/scripts/restore.sh /var/backups/campusos/campusos-backup-<TIMESTAMP>.tar.gz.enc \
    --posters-dir /opt/campusos/backend/data/posters
'
sudo systemctl start campusos-backend
curl -fsS https://campusos.example.com/api/health/ready
```

---

## 8. Updating & Rolling Back

### Update procedure

```bash
# 1. Record last known good commit & take an encrypted backup
sudo -u campusos git -C /opt/campusos rev-parse HEAD > /tmp/campusos.last_good_commit
sudo systemctl start campusos-backup.service

# 2. Pull latest code
sudo -u campusos git -C /opt/campusos fetch origin
sudo -u campusos git -C /opt/campusos pull --ff-only

# 3. Update backend deps & run migrations
sudo -u campusos bash -c '
  cd /opt/campusos/backend
  .venv/bin/pip install -e .
  .venv/bin/alembic upgrade head
'

# 4. Rebuild frontend
sudo -u campusos bash -c '
  cd /opt/campusos/frontend
  pnpm install --frozen-lockfile
  pnpm build
'

# 5. Restart services & verify
sudo systemctl restart campusos-backend campusos-frontend
curl -fsS https://campusos.example.com/api/health/ready
```

### Code rollback

```bash
PREV="$(cat /tmp/campusos.last_good_commit)"
sudo -u campusos git -C /opt/campusos checkout "$PREV"
sudo -u campusos bash -c 'cd /opt/campusos/frontend && pnpm build'
sudo systemctl restart campusos-backend campusos-frontend
curl -fsS https://campusos.example.com/api/health/ready
```

---

## 9. Logs & Secret Rotation

### Inspect structured PII-free logs

```bash
sudo journalctl -u campusos-backend -f -n 100
sudo journalctl -u campusos-frontend -f -n 100
sudo journalctl -u caddy -f -n 100
```

Every outbound portal request logs only sanitized URLs, HTTP status, redirect chain, elapsed milliseconds, and root exception class — never passwords, cookies, or roll numbers.

### Rotate `ENCRYPTION_KEY` without downtime

CampusOS uses `MultiFernet`:
1. Generate a new key (`NEW_KEY`).
2. Update `/opt/campusos/backend/.env`: `ENCRYPTION_KEY=<NEW_KEY>,<OLD_KEY>` (newest key **first**).
3. Run `sudo systemctl restart campusos-backend`.
