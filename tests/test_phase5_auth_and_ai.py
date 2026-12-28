"""Phase 5 tests: Individual User & Client auth, role-scoped project sharing, and dedicated BriefReady AI Assistant."""

from fastapi.testclient import TestClient

from main import app
from services.ai_assistant import run_assistant_chat
from services.analyzer import analyze_brief
from services.database import init_db

client = TestClient(app)


def test_demo_accounts_and_role_mismatch_protection(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "auth_demo.db"))
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")
    init_db()

    # Demo User login succeeds on User tab
    r_user = client.post(
        "/api/auth/login",
        json={"email": "user@briefready.demo", "password": "User@1234", "expected_role": "user"},
    )
    assert r_user.status_code == 200
    u_data = r_user.json()
    assert u_data["user"]["role"] == "user"
    assert u_data["token"]

    # Demo Client login succeeds on Client tab
    r_client = client.post(
        "/api/auth/login",
        json={"email": "client@briefready.demo", "password": "Client@1234", "expected_role": "client"},
    )
    assert r_client.status_code == 200
    c_data = r_client.json()
    assert c_data["user"]["role"] == "client"

    # Role mismatch rejected cleanly (403)
    r_mismatch = client.post(
        "/api/auth/login",
        json={"email": "client@briefready.demo", "password": "Client@1234", "expected_role": "user"},
    )
    assert r_mismatch.status_code == 403

    # /api/auth/me works with X-Session-Token and invalidates on logout
    me = client.get("/api/auth/me", headers={"X-Session-Token": u_data["token"]})
    assert me.status_code == 200
    assert me.json()["email"] == "user@briefready.demo"

    out = client.post("/api/auth/logout", headers={"X-Session-Token": u_data["token"]})
    assert out.status_code == 200
    assert out.json()["logged_out"] is True

    me_after = client.get("/api/auth/me", headers={"X-Session-Token": u_data["token"]})
    assert me_after.status_code == 401


def test_register_and_client_project_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "auth_scope.db"))
    init_db()

    # Register individual Team User and two separate Clients
    u = client.post("/api/auth/register", json={
        "full_name": "Arun Dev", "email": "arun@studio.dev", "password": "Password1!", "role": "user",
    }).json()
    c1 = client.post("/api/auth/register", json={
        "full_name": "Meena Client", "email": "meena@client.com", "password": "Password1!", "role": "client",
    }).json()
    c2 = client.post("/api/auth/register", json={
        "full_name": "Ravi Client", "email": "ravi@other.com", "password": "Password1!", "role": "client",
    }).json()

    # Duplicate email rejected
    dup = client.post("/api/auth/register", json={
        "full_name": "Dup", "email": "meena@client.com", "password": "Password1!", "role": "client",
    })
    assert dup.status_code == 409

    # Team User saves a project
    p = client.post(
        "/api/analyze",
        headers={"X-Session-Token": u["token"]},
        json={
            "text": "Need an e-commerce store with login, Razorpay payment and admin dashboard. Budget ₹25,000. Launch in 10 days.",
            "project_name": "Meena Store",
            "save_project": True,
        },
    ).json()
    pid = p["project_id"]

    # Before assignment, neither client can access it
    assert client.get("/api/projects", headers={"X-Session-Token": c1["token"]}).json() == []
    assert client.get(f"/api/projects/{pid}", headers={"X-Session-Token": c1["token"]}).status_code == 403

    # Team User shares project with Meena Client
    assign = client.patch(
        f"/api/projects/{pid}/assign-client",
        headers={"X-Session-Token": u["token"]},
        json={"client_email": "meena@client.com"},
    )
    assert assign.status_code == 200
    assert assign.json()["client_email"] == "meena@client.com"

    # Meena sees it; Ravi still does not
    c1_list = client.get("/api/projects", headers={"X-Session-Token": c1["token"]}).json()
    assert len(c1_list) == 1 and c1_list[0]["id"] == pid
    assert client.get("/api/projects", headers={"X-Session-Token": c2["token"]}).json() == []

    # Client cannot delete team user's project
    assert client.delete(f"/api/projects/{pid}", headers={"X-Session-Token": c1["token"]}).status_code == 403


def test_require_login_flag_blocks_anonymous_api(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "req_login.db"))
    monkeypatch.setenv("BRIEFREADY_REQUIRE_LOGIN", "1")
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")
    init_db()

    r_anon = client.get("/api/projects")
    assert r_anon.status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"email": "user@briefready.demo", "password": "User@1234", "expected_role": "user"},
    ).json()
    r_ok = client.get("/api/projects", headers={"X-Session-Token": login["token"]})
    assert r_ok.status_code == 200


def test_dedicated_briefready_ai_assistant_local_and_history(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "ai_chat.db"))
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    init_db()

    analysis = analyze_brief(
        "Need a simple e-commerce website like Amazon with login, Razorpay payment and admin dashboard. "
        "Complete within 10 days. Budget ₹15,000.",
        "Shop AI Test",
    )

    u = client.post(
        "/api/auth/login",
        json={"email": "user@briefready.demo", "password": "User@1234", "expected_role": "user"},
    ).json()
    c = client.post(
        "/api/auth/login",
        json={"email": "client@briefready.demo", "password": "Client@1234", "expected_role": "client"},
    ).json()

    # Team User asks about conflicts -> grounded answer + action chip
    r1 = client.post(
        "/api/assistant/chat",
        headers={"X-Session-Token": u["token"]},
        json={"message": "What are the conflicts?", "analysis_snapshot": analysis.model_dump()},
    )
    assert r1.status_code == 200
    body = r1.json()
    assert body["engine"] == "briefready_local_ai"
    assert "contradiction" in body["reply"].lower() or "conflict" in body["reply"].lower()
    assert body["spoken_reply"]
    assert len(body["history"]) == 2
    assert any(a["tab_id"] == "tab-risks" for a in body["actions"])

    # Tanglish budget question works naturally
    r_tl = client.post(
        "/api/assistant/chat",
        headers={"X-Session-Token": u["token"]},
        json={"message": "budget evlo bro?", "analysis_snapshot": analysis.model_dump()},
    )
    assert r_tl.status_code == 200
    assert "15,000" in r_tl.json()["reply"]

    # Client has SEPARATE isolated chat history
    c_hist = client.get("/api/assistant/history", headers={"X-Session-Token": c["token"]}).json()
    assert c_hist["messages"] == []

    # Client asking about tone gets warm collaborative framing
    r_c = client.post(
        "/api/assistant/chat",
        headers={"X-Session-Token": c["token"]},
        json={"message": "What about communication tone?", "analysis_snapshot": analysis.model_dump()},
    )
    assert r_c.status_code == 200
    assert r_c.json()["role_context"] == "client"
    assert "aligned" in r_c.json()["reply"].lower()

    # Clear user history
    clr = client.delete("/api/assistant/history", headers={"X-Session-Token": u["token"]})
    assert clr.status_code == 200
    assert clr.json()["cleared"] is True


def test_ai_assistant_uses_llm_when_configured_and_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "ai_llm.db"))
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    init_db()

    def ok_llm(provider, key, sys_prompt, history, msg):
        assert provider == "openai"
        assert "BriefReady AI" in sys_prompt
        return "Here is a concise LLM reply grounded in your project."

    res_ok = run_assistant_chat(
        user_message="Summarize this",
        user_key="u1",
        role_context="user",
        llm_chat_fn=ok_llm,
    )
    assert res_ok.engine == "llm:openai"
    assert "concise LLM reply" in res_ok.reply

    def broken_llm(*_args):
        raise RuntimeError("network down")

    res_fb = run_assistant_chat(
        user_message="Who are you?",
        user_key="u1",
        role_context="user",
        llm_chat_fn=broken_llm,
    )
    assert res_fb.engine == "briefready_local_ai"
    assert res_fb.is_llm_response is False
    assert "network down" in (res_fb.llm_warning or "")
    assert "BriefReady Assistant" in res_fb.reply


def test_public_demo_accounts_cold_start_and_no_admin_exposure(tmp_path, monkeypatch):
    from pathlib import Path
    from services.database import _connect

    # Fresh cold-start DB without calling init_db() manually (simulates Vercel /tmp cold start)
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "vercel_cold.db"))
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")

    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["demo_mode"] is True

    demo_res = client.get("/api/auth/demo-accounts")
    assert demo_res.status_code == 200
    demos = demo_res.json()

    # Exactly the 4 non-admin demo accounts matching backend roles, never admin or karthik
    emails = [d["email"] for d in demos]
    assert emails == [
        "user@briefready.demo",
        "freelancer@briefready.demo",
        "client@briefready.demo",
        "owner@briefready.demo",
    ]
    assert all(d["role"] != "admin" for d in demos)
    assert "admin@briefready.demo" not in str(demos).lower()
    assert "Admin@1234" not in str(demos)

    # Every demo account authenticates ONLY with its EXACT matching backend role
    for d in demos:
        login_res = client.post(
            "/api/auth/login",
            json={
                "email": d["email"],
                "password": d["password"],
                "expected_role": d["role"],
            },
        )
        assert login_res.status_code == 200, f"Demo login failed for {d['email']}: {login_res.text}"
        assert login_res.json()["user"]["email"] == d["email"]
        assert login_res.json()["user"]["role"] == d["role"]

    # Strict role mismatch rejection (even between user & freelancer, or client & project_owner!)
    assert client.post(
        "/api/auth/login",
        json={"email": "user@briefready.demo", "password": "User@1234", "expected_role": "freelancer"},
    ).status_code == 403
    assert client.post(
        "/api/auth/login",
        json={"email": "freelancer@briefready.demo", "password": "Free@1234", "expected_role": "user"},
    ).status_code == 403
    assert client.post(
        "/api/auth/login",
        json={"email": "client@briefready.demo", "password": "Client@1234", "expected_role": "project_owner"},
    ).status_code == 403
    assert client.post(
        "/api/auth/login",
        json={"email": "owner@briefready.demo", "password": "Owner@1234", "expected_role": "client"},
    ).status_code == 403
    assert client.post(
        "/api/auth/login",
        json={"email": "owner@briefready.demo", "password": "Owner@1234", "expected_role": "admin"},
    ).status_code == 403

    # Seeded DB contains only the 4 public non-admin demo accounts
    with _connect() as conn:
        seeded_emails = sorted(r[0] for r in conn.execute("SELECT email FROM users").fetchall())
    assert seeded_emails == [
        "client@briefready.demo",
        "freelancer@briefready.demo",
        "owner@briefready.demo",
        "user@briefready.demo",
    ]
    assert "karthik@briefready.demo" not in seeded_emails

    assert client.post(
        "/api/auth/login",
        json={"email": "admin@briefready.demo", "password": "Admin@1234", "expected_role": "admin"},
    ).status_code == 401
    assert client.post(
        "/api/auth/login",
        json={"email": "karthik@briefready.demo", "password": "Free@1234", "expected_role": "freelancer"},
    ).status_code == 401

    # Demo mode disabled -> endpoint stays 404 and health reports false
    monkeypatch.delenv("BRIEFREADY_DEMO_MODE", raising=False)
    assert client.get("/api/health").json()["demo_mode"] is False
    assert client.get("/api/auth/demo-accounts").status_code == 404

    # Frontend UI check: 5 dashboards, separate admin login modal, non-blocking restore, i18n, and no admin creds leaked
    root = Path(__file__).resolve().parent.parent
    html = (root / "static" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "static" / "app.js").read_text(encoding="utf-8")
    i18n_js = (root / "static" / "i18n.js").read_text(encoding="utf-8")
    assert "DEMO LOGIN CREDENTIALS" in html
    assert "app.js?v=3.6" in html
    assert "i18n.js?v=1.0" in html
    for dom_id in (
        "viewTeamDash",
        "viewFreelancerDash",
        "viewClientDash",
        "viewOwnerDash",
        "viewAdminDash",
        "adminLoginModal",
        "roleTabUser",
        "roleTabFreelancer",
        "roleTabClient",
        "roleTabOwner",
        "uiLangSelect",
    ):
        assert f'id="{dom_id}"' in html, f"Missing UI element: {dom_id}"
    assert "Autofill" in app_js
    assert "Copy Email" in app_js
    assert "Copy Password" in app_js
    assert "initApp().then(() => handleEmailActionTokensOnLoad())" not in app_js
    assert ".finally(() => restoreSessionOnLoad())" in app_js
    assert "d.role === \"user\" ? \"freelancer\"" not in app_js
    assert "function dashboardForRole" in app_js
    assert "admin@briefready.demo" not in html.lower()
    assert "admin@briefready.demo" not in app_js.lower()
    assert "Admin@1234" not in html
    assert "Admin@1234" not in app_js
    # Localization coverage: English, Tamil, Hindi, Spanish, French
    for lang_key in ("en:", "ta:", "hi:", "es:", "fr:"):
        assert lang_key in i18n_js
    assert "தமிழ்" in i18n_js


def test_direct_login_cold_start_seeds_only_four_non_admin_demo_accounts(tmp_path, monkeypatch):
    from services.database import _connect

    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "vercel_direct_login.db"))
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")

    res = client.post(
        "/api/auth/login",
        json={"email": "user@briefready.demo", "password": "User@1234", "expected_role": "user"},
    )
    assert res.status_code == 200
    assert res.json()["user"]["email"] == "user@briefready.demo"
    assert res.json()["user"]["role"] == "user"

    with _connect() as conn:
        seeded_emails = sorted(r[0] for r in conn.execute("SELECT email FROM users").fetchall())
    assert seeded_emails == [
        "client@briefready.demo",
        "freelancer@briefready.demo",
        "owner@briefready.demo",
        "user@briefready.demo",
    ]


def test_project_owner_rbac_admin_reg_blocked_and_legacy_db_migration(tmp_path, monkeypatch):
    import sqlite3
    from services.auth import create_admin_account, hash_password
    from services.database import init_db

    db_file = tmp_path / "legacy_upgrade.db"
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(db_file))
    # Simulate a legacy DB without 'project_owner' in users/sessions CHECK constraints
    with sqlite3.connect(str(db_file)) as conn:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'freelancer', 'client', 'admin')),
                password_hash TEXT NOT NULL,
                is_suspended INTEGER NOT NULL DEFAULT 0,
                email_verified INTEGER NOT NULL DEFAULT 0,
                email_verified_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE sessions (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'freelancer', 'client', 'admin')),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )
        conn.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, 0, 1, ?, ?)",
            ("usr_legacy_1", "legacy@test.org", "Legacy User", "client", hash_password("Legacy@1234"), "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )
        conn.commit()

    # Migration preserves email_verified=1 and allows project_owner
    init_db()
    with sqlite3.connect(str(db_file)) as conn:
        row = conn.execute("SELECT email_verified FROM users WHERE id='usr_legacy_1'").fetchone()
    assert row[0] == 1

    # Public registration CANNOT create admin accounts
    adm_reg = client.post(
        "/api/auth/register",
        json={"full_name": "Fake Admin", "email": "fake@admin.test", "password": "Password@123", "role": "admin"},
    )
    assert adm_reg.status_code == 403

    # Project Owner can register, create marketplace projects, and create workflows — but NOT access Admin APIs
    ow_reg = client.post(
        "/api/auth/register",
        json={"full_name": "Maya Owner", "email": "maya@owner.test", "password": "Password@123", "role": "project_owner"},
    )
    assert ow_reg.status_code == 200
    assert ow_reg.json()["user"]["role"] == "project_owner"
    ow_hdr = {"X-Session-Token": ow_reg.json()["token"]}

    mp = client.post(
        "/api/marketplace/projects",
        headers=ow_hdr,
        json={
            "title": "Owner Portal App",
            "category": "Web Development",
            "skills": ["react", "fastapi"],
            "budget_min": 30000,
            "budget_max": 60000,
            "currency": "INR",
            "timeline_days": 21,
            "description": "Build a clean SaaS onboarding portal with role-based dashboards and reports.",
            "publish": True,
        },
    )
    assert mp.status_code == 200
    wf = client.post(
        "/api/workflow/drafts",
        headers=ow_hdr,
        json={"project_name": "Owner Brief", "details_text": "Need a booking dashboard with Razorpay and admin panel."},
    )
    assert wf.status_code == 200
    wf_dash = client.get("/api/workflow", headers=ow_hdr)
    assert wf_dash.status_code == 200
    assert any(w["project_name"] == "Owner Brief" for w in wf_dash.json()["workflows"])
    assert client.get("/api/admin/dashboard", headers=ow_hdr).status_code == 403

    from pathlib import Path
    mp_js = (Path(__file__).resolve().parent.parent / "static" / "marketplace.js").read_text(encoding="utf-8")
    assert "/api/workflow/dashboard" not in mp_js

    # Separate Admin login succeeds ONLY for CLI-provisioned admin with expected_role='admin'
    create_admin_account("Real Admin", "admin@org.test", "AdminSecret#2026")
    assert client.post(
        "/api/auth/login",
        json={"email": "admin@org.test", "password": "AdminSecret#2026", "expected_role": "user"},
    ).status_code == 403
    adm_ok = client.post(
        "/api/auth/login",
        json={"email": "admin@org.test", "password": "AdminSecret#2026", "expected_role": "admin"},
    )
    assert adm_ok.status_code == 200
    assert adm_ok.json()["user"]["role"] == "admin"
    assert client.get("/api/admin/dashboard", headers={"X-Session-Token": adm_ok.json()["token"]}).status_code == 200
