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

## 4. SQLite → PostgreSQL Migration Plan (Proposal — Not Yet Applied)

BriefReady currently stays on **SQLite** as requested. When you are ready for concurrent multi-worker traffic, managed backups, or cloud hosting (RDS / Cloud SQL / Neon / Supabase):

1. **Choose driver + ORM/migration stack**: Add `psycopg[binary]>=3.2`, `SQLAlchemy>=2.0`, and `alembic>=1.14` to `requirements.txt`.
2. **Database connection factory**: Update `services/database.py` to branch on `DATABASE_URL`:
   - Convert SQLite `?` placeholders → `%s` (or SQLAlchemy bound parameters `:name`).
   - Replace `PRAGMA foreign_keys = ON` and `sqlite_master` checks with Alembic migrations.
   - Replace `INTEGER PRIMARY KEY AUTOINCREMENT` with `SERIAL` / `BIGSERIAL` (or SQLAlchemy `Identity`).
   - Convert `INSERT OR IGNORE` / `ON CONFLICT(...) DO UPDATE` to PostgreSQL syntax (`INSERT ... ON CONFLICT DO NOTHING` / `DO UPDATE`).
   - Store timestamps as `TIMESTAMPTZ` and JSON payloads as `JSONB` (enables indexing on skills/analysis fields).
3. **One-time data copy script**:
   - Export all tables from `briefready.db` in FK order (`users`, `sessions`, `email_tokens`, `projects`, `requirements`, `decisions`, `brief_versions`, `assistant_messages`, `client_workflows`, `workflow_notifications`, `freelancer_profiles`, `marketplace_projects`, `proposals`, `milestones`, `payment_transactions`, `webhook_events`, `conversations`, `chat_messages`, `reviews`, `reports_disputes`, `uploaded_files`, `platform_notifications`).
   - Load into PostgreSQL inside a transaction and verify row counts match.
4. **Object storage for uploads**: Move `/data/uploads` to S3 / GCS / Cloudflare R2 with server-authorized streaming or short-lived signed URLs.
5. **Backups & rollout**: Take a snapshot of `briefready.db` before cutover, run the full pytest security suite against a test PostgreSQL instance, then flip `DATABASE_URL` in production.

Let me know when you want me to implement this PostgreSQL migration.
