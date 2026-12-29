# CampusOS Production Deployment Guide (Vercel + Render + Neon)

CampusOS deploys cleanly with **zero Docker, zero Caddy, zero Redis, and zero Supabase**:

- **Frontend — Vercel (Next.js App Router)** (`frontend/`): Serves the web UI and proxies `/api/*` (including SSE sync progress and `HttpOnly` cookies) to Render — or connects directly over same-site custom subdomains.
- **Backend — Render (Single Always-On FastAPI Web Service)** (`backend/`, configured by [`render.yaml`](render.yaml)): One always-on `starter` instance (`--workers 1`) handling async PSG Tech portal logins, SSE sync streams, cooldown enforcement, and rolling session cookies. **Nothing durable is stored in Render memory or on Render's ephemeral disk.**
- **Database — Neon (Serverless PostgreSQL)**: Authoritative persistent store for all student datasets, rolling sessions (`400`-day browser max), encrypted portal cookies, encrypted consented passwords (`MultiFernet`), sync cooldown timestamps, `sync_runs`, sync locks, failed-login rate limits, student photos, and EXIF-stripped event posters.

---

## 1. Set Up PostgreSQL on Neon

1. Sign in to [Neon](https://console.neon.tech) and create a project (choose the region closest to your Render service — e.g. **Singapore / Asia Pacific**).
2. Create a database (default `neondb` or `campusos`).
3. In **Connection Details**, copy **two** connection strings (both with `?sslmode=require`):
   - **Pooled connection string** (`-pooler` in hostname) → used as **`DATABASE_URL`** on Render for normal app traffic.
   - **Direct connection string** (no `-pooler`) → used as **`DIRECT_DATABASE_URL`** on Render so `alembic upgrade head` runs reliably outside PgBouncer transaction pooling.
4. Keep Neon's built-in **Point-in-Time Recovery (PITR) / history retention** enabled. You can also take offline encrypted dumps at any time using `scripts/backup.sh` with `DIRECT_DATABASE_URL`.

---

## 2. Generate Fresh Production Secrets

Run locally (never reuse dev keys and never commit secrets to git):

```bash
# 1. Fernet ENCRYPTION_KEY (encrypts consented passwords & portal cookies in Neon)
python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'

# 2. CSRF_SECRET (>= 32 chars)
openssl rand -hex 32
```

---

## 3. Deploy the Backend API on Render (Single Always-On Instance)

1. Push this repository (including [`render.yaml`](render.yaml)) to GitHub.
2. In the [Render Dashboard](https://dashboard.render.com), click **New + → Blueprint** and connect the repository.
3. Render detects [`render.yaml`](render.yaml) and creates the single always-on **`campusos-api`** web service:
   - **Plan:** `starter` (always-on — never spins down)
   - **Instances:** `1` (`--workers 1` so live SSE reconnect streams attach cleanly to the same process while Neon holds all durable state)
   - **Root Directory:** `backend`
   - **Build Command:** `pip install --upgrade pip && pip install .`
   - **Pre-Deploy Command:** `alembic upgrade head` (automatically migrates Neon before each release goes live)
   - **Start Command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
   - **Health Check Path:** `/api/health/live` (keeps continuous probes lightweight so Neon compute can auto-suspend when idle; `/api/health/ready` runs a live `SELECT 1` DB check for post-deploy verification)
4. Fill in the prompted `sync: false` environment variables in Render:

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Neon **pooled** URI (`postgresql://...@ep-xxx-pooler.../neondb?sslmode=require`) |
| `DIRECT_DATABASE_URL` | Neon **direct** URI (`postgresql://...@ep-xxx.../neondb?sslmode=require`) |
| `FRONTEND_ORIGIN` | Your Vercel frontend origin (e.g. `https://your-app.vercel.app` or `https://app.yourdomain.com`, no trailing slash) |
| `ENCRYPTION_KEY` | Generated Fernet key from Step 2 |
| `CSRF_SECRET` | Generated 64-char hex secret from Step 2 |
| `SENTRY_DSN` | *(Optional)* Sentry DSN — PII is scrubbed automatically |
| `GEMINI_API_KEY` | *(Optional)* Gemini key for department-only sync wait-zone quizzes |

5. Review the pre-populated defaults in `render.yaml` and adjust if needed:
   - `MANUAL_SYNC_COOLDOWN_SECONDS=600` (10-minute cooldown after a successful manual sync)
   - `FAILED_RETRY_COOLDOWN_SECONDS=60` (1-minute cooldown before retrying failed datasets)
   - `AUTO_SYNC_STALE_HOURS=6` (background auto-sync threshold when returning to the site or leaving a tab open)
   - `SESSION_TTL_DAYS=400` (browser maximum cookie lifetime, rolled forward automatically)
   - `DEMO_MODE=NO` (leave `NO` in production; set `YES` only on preview/demo deployments)
6. Wait for the first deploy to finish and copy your Render URL (e.g. `https://campusos-api.onrender.com`).
7. Verify backend health and Neon connectivity:

```bash
curl -fsS https://campusos-api.onrender.com/api/health/live
curl -fsS https://campusos-api.onrender.com/api/health/ready
```

Both endpoints must return HTTP `200` with `"status": "ok"` (and `"database": "ok"` on `/api/health/ready`).

### Verify PSG Tech Portal TLS Reachability from Render (Read-Only GET)

Open **Render Dashboard → `campusos-api` → Shell** and run a single read-only GET (no credentials):

```bash
python -c '
import asyncio, time
from app.portal.client import PortalConfig, STUDZONE1_BASE, STUDZONE2_BASE, _new_async_http_client

async def check():
    cfg = PortalConfig()
    for name, url in (("studzone1", STUDZONE1_BASE), ("studzone2", STUDZONE2_BASE)):
        c = _new_async_http_client(cfg)
        t0 = time.monotonic()
        try:
            r = await c.get(url)
            print(name, "HTTP", r.status_code, f"{(time.monotonic()-t0)*1000:.0f}ms", str(r.url))
        finally:
            await c.aclose()

asyncio.run(check())
'
```

Both `studzone1` and `studzone2` should print `HTTP 200` with strict TLS verification (`PORTAL_VERIFY_TLS=true`, using the bundled Sectigo R46 intermediate CA).

---

## 4. Deploy the Frontend on Vercel

1. In the [Vercel Dashboard](https://vercel.com/new), import the GitHub repository.
2. Set **Root Directory** to `frontend` (Framework Preset: **Next.js**, Install Command: `pnpm install --frozen-lockfile`, Build Command: `pnpm build`).
3. Choose **either Option A (default `/api` proxy) or Option B (same-site custom subdomains)** so `HttpOnly`, `Secure`, `SameSite=Lax` cookies and SSE sync progress work in every browser (including Safari/iOS):

### Option A: Vercel `/api/*` Proxy (Default — No Custom Domain Required)

Works immediately with `*.vercel.app` + `*.onrender.com`. The Next.js App Router proxy at [`frontend/app/api/[...path]/route.ts`](frontend/app/api/%5B...path%5D/route.ts) streams SSE (`maxDuration = 300`, `x-accel-buffering: no`) and forwards all `Set-Cookie` headers on the same origin.

- **Vercel Environment Variables:**
  - `BACKEND_URL` = `https://campusos-api.onrender.com` (no trailing slash)
  - `NEXT_PUBLIC_API_BASE_URL` = *(leave blank / unset)*
  - `NEXT_PUBLIC_SHOW_SYNC_STATUS` = `NO` *(or `YES` to show detailed sync banners)*
- **Render Environment Variables:**
  - `FRONTEND_ORIGIN` = `https://<your-vercel-domain>.vercel.app` (or your custom domain)
  - `COOKIE_DOMAIN` = *(leave blank)*
  - `COOKIE_SECURE` = `true`
  - `COOKIE_SAMESITE` = `lax`

### Option B: Same-Site Custom Subdomains (Best for Direct SSE & Direct Client IP)

Use `https://app.yourdomain.com` on Vercel and `https://api.yourdomain.com` on Render so browsers talk directly to Render (zero Vercel proxy overhead/timeout on SSE sync streams, and Render sees each student's exact IP address for rate limiting) while keeping first-party `SameSite=Lax` cookies.

- **DNS:**
  - Attach `app.yourdomain.com` to your Vercel project.
  - Attach `api.yourdomain.com` to your Render `campusos-api` service.
- **Vercel Environment Variables:**
  - `BACKEND_URL` = `https://api.yourdomain.com`
  - `NEXT_PUBLIC_API_BASE_URL` = `https://api.yourdomain.com`
  - `NEXT_PUBLIC_SHOW_SYNC_STATUS` = `NO` *(or `YES`)*
- **Render Environment Variables:**
  - `FRONTEND_ORIGIN` = `https://app.yourdomain.com`
  - `COOKIE_DOMAIN` = `.yourdomain.com`
  - `COOKIE_SECURE` = `true`
  - `COOKIE_SAMESITE` = `lax`

4. Deploy on Vercel, then re-verify `FRONTEND_ORIGIN` on Render matches the exact `https://` URL of your deployed Vercel app (no trailing slash). If you updated `FRONTEND_ORIGIN` on Render, wait for Render to finish redeploying.

---

## 5. Create the First Super Admin

CampusOS ships with **no default admin account or password**. In **Render Dashboard → `campusos-api` → Shell**, run the one-time interactive bootstrap CLI:

```bash
python -m app.cli create-super-admin
```

Then sign in at `https://<your-frontend-domain>/admin`.

---

## 6. Post-Deploy Verification Checklist

1. **Health checks**: `GET https://<your-frontend-domain>/api/health/live` and `/api/health/ready` both return `200` with `"status": "ok"`.
2. **Cookies**: Sign in as a student and inspect browser DevTools → Application → Cookies:
   - `ecampus_session` has `HttpOnly`, `Secure`, `SameSite=Lax`, and ~400-day expiry.
   - `campusos_csrf` has `Secure`, `SameSite=Lax`.
3. **Sync progress & cooldown**:
   - First login runs a full SSE sync immediately.
   - Click manual Sync on the dashboard → succeeds → Sync button disables with a `10:00` countdown. Refreshing the page or opening a second device shows the exact same remaining countdown enforced by Neon.
   - Logging out and logging back in triggers a full sync immediately regardless of the cooldown.
4. **Render restart persistence**:
   - In Render Dashboard, trigger **Manual Deploy → Restart service**.
   - Refresh the browser: student stays logged in, cooldown state persists, and any uploaded event posters still load (stored in Neon PostgreSQL).
5. **Logout & Log out of all devices**:
   - Settings → **Log out of all devices** invalidates sessions on every open browser/device and deletes stored encrypted passwords.

---

## 7. Updating, Backups, & Secret Rotation

### Deploying updates

- Push to `main`:
  - **Render** automatically installs dependencies, runs `preDeployCommand: alembic upgrade head` against Neon (`DIRECT_DATABASE_URL`), and performs a zero-downtime swap once `/api/health/live` passes.
  - **Vercel** automatically builds and deploys `frontend/`.

### Encrypted offline backups (optional alongside Neon PITR)

```bash
export DATABASE_URL="postgresql://<user>:<pass>@ep-xxx.<region>.aws.neon.tech/neondb?sslmode=require"
export BACKUP_ENCRYPTION_KEY="$(openssl rand -hex 32)" # Save offline!
export BACKUP_DIR="./backups"

./scripts/backup.sh
# Restore into a target Neon branch/database:
./scripts/restore.sh ./backups/campusos-backup-<TIMESTAMP>.tar.gz.enc --target-db-url "$TARGET_NEON_DIRECT_URL"
```

### Rotating `ENCRYPTION_KEY` without downtime

CampusOS uses `MultiFernet`:
1. Generate a new Fernet key (`NEW_KEY`).
2. In Render Dashboard → Environment, set `ENCRYPTION_KEY=<NEW_KEY>,<OLD_KEY>` (newest key **first**).
3. Save & deploy — existing encrypted passwords and portal cookies decrypt cleanly with `<OLD_KEY>` while new writes encrypt with `<NEW_KEY>`.
