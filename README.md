# BriefReady v3.0 — AI-Powered Freelance Marketplace

A dark obsidian / deep-purple FastAPI + plain HTML/CSS/JS **freelance marketplace** powered by BriefReady's verified requirement-understanding engine, **preserving all 17 original BriefReady features**, the **Client ↔ Freelancer Approval Workflow**, the **Wait-for-Speaker Voice Assistant**, **Real-Time WebSocket Messaging**, **Explainable AI Freelancer Matching**, **Milestones & Sandbox Payment Architecture**, **Reviews & Disputes**, and **Admin Moderation Dashboard**.

> **Honest Prototype & Security Notice:**
> - **AI Engine:** When no OpenAI / Gemini / Anthropic API key is set in `.env`, BriefReady runs in **transparent Rule-Based Fallback Mode** and never labels rule-based output as genuine LLM output. Use the **Verify AI** button in the top banner to test live API connectivity (`POST /api/ai/verify`).
> - **Payments:** Razorpay Test Mode (`rzp_test_*`) and Stripe Test Mode (`sk_test_*`) REST integrations are wired in `services/payments.py`. Without sandbox keys, initiating payment returns `requires_gateway_key` — real payments are never simulated and escrow protection is never falsely claimed.

---

## Project Structure

```text
briefready_codewarriors/
├── main.py                       # FastAPI app, auth routes, legacy 17-feature & workflow routes
├── schemas.py                    # Pydantic v2 models (all roles, AI, workflow, auth)
├── requirements.txt
├── .env.example
├── routers/
│   └── marketplace_routes.py     # Marketplace, Profiles, Matching, WS Chat, Milestones, Trust & Admin
├── services/
│   ├── auth.py                   # PBKDF2-SHA256 auth, sessions, 4 roles & suspension checks
│   ├── database.py               # SQLite persistence + safe migrations (PostgreSQL-ready layout)
│   ├── llm_provider.py           # OpenAI / Gemini / Anthropic client, error classifier & /api/ai/verify
│   ├── ai_assistant.py           # Honest dual-engine chat, memory, follow-ups, quotes & message drafting
│   ├── extractor.py              # Magic-byte TXT/PDF/DOCX extraction & 6 demo presets
│   ├── analyzer.py               # Validation, off-topic guard, LLM dispatch, verbatim quote verifier
│   ├── fallback_engine.py        # Rule-based core (currency-safe comma split, offsets, readiness, diff)
│   ├── analysis_modules.py       # Contradictions, tone, creep, guardrails, budget, integrations, etc.
│   ├── multilingual.py           # EN, TA, HI, ES, FR, Tanglish detection & localized reply packs
│   ├── workflow.py               # Client Draft -> Split -> Freelancer Review -> Re-Split -> Approve
│   ├── uploads.py                # Secure UUID file storage with extension + magic-byte checks
│   ├── marketplace.py            # Projects, Freelancer profiles, Proposals, Hiring & 6-factor AI Matching
│   ├── payments.py               # Milestones, Deliverables & honest Razorpay/Stripe sandbox integration
│   ├── messaging.py              # Persistent conversations + WebSocket ConnectionManager + notifications
│   └── trust_admin.py            # Reviews/ratings, reports/disputes & Admin analytics/moderation
├── static/
│   ├── index.html                # Full responsive shell (3 dashboards + Marketplace + Chat + AI + Voice)
│   ├── styles.css                # Dark black / deep purple / neon purple theme
│   ├── app.js                    # Auth modal (3 roles), routing, 17-feature workspace & history
│   ├── marketplace.js            # Marketplace, Client/Freelancer/Admin dashboards, WS Chat & AI Verify
│   ├── workflow.js               # Client Draft & Freelancer Approval workflow UI
│   ├── ai_assistant.js           # Dedicated BriefReady AI Assistant drawer (shows llm_warning honestly)
│   ├── voice_core.js             # EN/Tanglish/Tamil intents, silence-wait buffer & AI routing
│   └── voice_assistant.js        # Continuous mic controller, pause wait & TTS echo guard
└── tests/
    ├── test_phase1.py .. test_phase4.py
    ├── test_phase5_auth_and_ai.py
    ├── test_phase6_workflow.py
    ├── test_phase7_marketplace.py
    └── test_voice_assistant.js
```

---

## Quick Start (Windows CMD)

```bat
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
copy .env.example .env
uvicorn main:app --reload
```

## Quick Start (macOS / Linux)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload
```

Open **`http://127.0.0.1:8000`** in **Google Chrome** (recommended for Web Speech API voice features).  
Interactive OpenAPI documentation is available at **`http://127.0.0.1:8000/docs`**.

---

## Security Defaults & Production Setup

By default, BriefReady requires login on all private, AI, file-download, workflow, messaging, and admin routes, and **does not create demo or default admin accounts**.

- **Create your own Admin account:**
  ```bash
  python3 scripts/create_admin.py --email admin@yourdomain.com --name "Platform Admin"
  ```
- **Local Demo Mode (development only):** Set `BRIEFREADY_DEMO_MODE=1` in `.env` before starting the server to seed local demo accounts and show demo sign-in buttons in the UI. Never enable demo mode in production.
- **Email Verification & Password Reset:** Set `EMAIL_PROVIDER=resend` (with `RESEND_API_KEY` and `EMAIL_FROM`) or `EMAIL_PROVIDER=smtp` (with `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`).
- **Deployment, HTTPS & PostgreSQL Migration Plan:** See [`DEPLOYMENT.md`](DEPLOYMENT.md) and [`Dockerfile`](Dockerfile).

---

## Running Automated Tests

```bash
python -m pytest -v
node --test tests/test_voice_assistant.js
```
