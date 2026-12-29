# BriefReady v3.0 — Production Deployment Guide (HTTPS) & PostgreSQL Migration Plan

## 1. Required Production Settings

Create a `.env` file (never commit it to git) from `.env.example`:

```env
BRIEFREADY_ENV=production
BRIEFREADY_DEMO_MODE=0
BRIEFREADY_ENABLE_DOCS=0
BRIEFREADY_PUBLIC_URL=https://yourdomain.com
BRIEFREADY_ALLOWED_ORIGINS=https://yourdomain.com
BRIEFREADY_DB_PATH=/data/briefready.db
BRIEFREADY_UPLOAD_DIR=/data/uploads

# AI provider (optional; backend-only)
LLM_PROVIDER=gemini
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_VERSION=v1beta

# Email verification & password reset (choose resend or smtp)
EMAIL_PROVIDER=disabled
EMAIL_FROM=no-reply@yourdomain.com
RESEND_API_KEY=
# Or SMTP:
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
SMTP_USE_TLS=1

# Razorpay TEST MODE only (rzp_live_* is blocked by design)
RAZORPAY_KEY_ID=
RAZORPAY_KEY_SECRET=
RAZORPAY_WEBHOOK_SECRET=
```

Key security defaults enforced automatically:
- **Login required by default** on every private route (AI, files, analyses, projects, workflows, milestones, messaging, admin).
- **Demo accounts are never created** unless `BRIEFREADY_DEMO_MODE=1`.
- **No default admin account** is created in production.
- **PBKDF2-HMAC-SHA256 at 600,000 iterations** (legacy 120k hashes auto-upgrade on login).
- **Security headers** (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy` allowing `microphone=(self)`, `CSP`, and `HSTS` on HTTPS/production).
- **File downloads** require login + access check and return `Content-Disposition: attachment` + `X-Content-Type-Options: nosniff`.
- **Rate limiting** on login, register, password reset, email verification, `/api/ai/*`, `/api/assistant/*`, `/api/analyze`, and `/api/extract`.

> **Note on multi-worker deployments:** The built-in rate limiter and WebSocket room hub are in-memory (single-process safe). For horizontal scaling / multiple uvicorn workers, run Redis and back both rate limiting and WebSocket pub/sub with Redis.

---

## 2. Build & Run with Docker

```bash
docker build -t briefready:3.0 .

docker run -d \
  --name briefready \
  --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  --env-file .env \
  -v briefready_data:/data \
  briefready:3.0
```

Create your first **Admin account** with a password you choose:

```bash
docker exec -it briefready python scripts/create_admin.py --email admin@yourdomain.com --name "Site Admin"
```

*(Without Docker: `python scripts/create_admin.py --email admin@yourdomain.com --name "Site Admin"`.)*

---

## 3. HTTPS Reverse Proxy (Caddy — recommended)

Chrome requires **HTTPS** (or `localhost`) for the Voice Assistant microphone API. Put Caddy in front of `127.0.0.1:8000` for automatic Let's Encrypt TLS:

```caddyfile
yourdomain.com {
    encode gzip
    reverse_proxy 127.0.0.1:8000
}
```

Caddy automatically sets `X-Forwarded-Proto: https`, handles WebSocket upgrades (`/ws/chat/*`), and renews TLS certificates.

### Razorpay Test Mode Webhook

In Razorpay Dashboard (**Test Mode → Webhooks**):
- URL: `https://yourdomain.com/api/payments/razorpay/webhook`
- Secret: same value as `RAZORPAY_WEBHOOK_SECRET`
- Events: `payment.captured`, `order.paid`, `payment.failed`

---

## 4. Neon PostgreSQL Support (Vercel Production & Multi-Worker)

BriefReady supports **both** persistence backends seamlessly:
- **PostgreSQL (Neon / managed Postgres):** Automatically enabled when `DATABASE_URL` is set (and `BRIEFREADY_DB_PATH` is not overriding it). Uses `psycopg[binary,pool]` with `prepare_threshold=None` for Neon PgBouncer transaction pooling, `sslmode=require`, `min_size=0` / `max_size=4` serverless-safe pool bounds, and advisory-locked idempotent schema initialization (`DATABASE_URL_UNPOOLED` preferred for DDL).
- **SQLite (local Windows/macOS/Linux dev & tests):** Automatically used when `BRIEFREADY_DB_PATH` is set or `DATABASE_URL` is absent.

> **Never modify `DATABASE_URL` or run migrations automatically from application startup.**
> `init_db()` only executes idempotent `CREATE TABLE IF NOT EXISTS`, additive `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, and `CREATE INDEX IF NOT EXISTS`. Existing rows, passwords, and admin accounts are never overwritten.

### Safe Backup Procedure (Before Any Production Cutover)
1. **Neon branch / snapshot backup:** In the Neon Console, create a named branch or restore point from `main` before deploying or migrating (e.g. `backup-before-pg-auth-cutover`).
2. **Optional SQL export (`pg_dump`):** Using `DATABASE_URL_UNPOOLED` locally (never paste secrets into git/chat):
   ```bash
   pg_dump "$DATABASE_URL_UNPOOLED" --format=custom --file="briefready_neon_backup_$(date +%Y%m%d).dump"
   ```
3. **If migrating an existing SQLite file:** Make a read-only copy first:
   ```bash
   cp /path/to/briefready.db /path/to/briefready_backup_$(date +%Y%m%d).db
   ```

### Exact Manual Production Steps
1. Verify Vercel Production already has `DATABASE_URL` (pooled Neon URL) and `DATABASE_URL_UNPOOLED` (direct Neon URL). Do **not** set `BRIEFREADY_DB_PATH` in Vercel Production.
2. *(Optional, only if you have existing local SQLite data to copy into Neon)*:
   ```bash
   # Preview row counts without writing anything
   python scripts/migrate_sqlite_to_postgres.py --source briefready_backup.db --dry-run

   # Execute idempotent copy (ON CONFLICT DO NOTHING — never overwrites existing rows)
   python scripts/migrate_sqlite_to_postgres.py --source briefready_backup.db --confirm-migrate
   ```
3. Deploy the updated branch to Vercel (manually after review).
4. Verify backend selection (no secrets exposed):
   ```bash
   curl -s https://prototype-genfahh.vercel.app/api/health
   # Confirm response includes: "db_backend": "postgresql", "db_pooled": true
   ```
5. Provision an Admin account against Neon if none exists yet:
   ```bash
   python scripts/create_admin.py --email admin@yourdomain.com --name "Platform Admin"
   ```
6. Verify login and session persistence against production:
   - Sign in via `POST /api/auth/login` (or the UI) and confirm `GET /api/auth/me` returns HTTP `200` with the user profile across repeated refreshes.
   - Check Vercel logs to ensure zero database connection errors or secret leakage.
