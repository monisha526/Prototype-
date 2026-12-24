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
