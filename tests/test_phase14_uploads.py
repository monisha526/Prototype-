"""Phase 14 tests: Persistent attachment storage, Vercel read-only fix, permissions, and error handling."""

from __future__ import annotations

import errno
import os
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from main import app
from services.database import _connect, init_db, reset_db_cache
from services.uploads import (
    UploadError,
    get_storage_backend,
    get_storage_info,
    save_uploaded_file,
)

client = TestClient(app)


def _setup_client_and_project(tmp_path: Path, monkeypatch, upload_dir: bool = True):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "uploads_test.db"))
    if upload_dir:
        monkeypatch.setenv("BRIEFREADY_UPLOAD_DIR", str(tmp_path / "uploads"))
    init_db()
    c_reg = client.post(
        "/api/auth/register",
        json={"full_name": "Client Owner", "email": f"co_{uuid.uuid4().hex[:6]}@ex.com", "password": "Password@123", "role": "client"},
    )
    assert c_reg.status_code == 200, c_reg.text
    c_hdr = {"X-Session-Token": c_reg.json()["token"]}

    f_reg = client.post(
        "/api/auth/register",
        json={"full_name": "Free Lancer", "email": f"fl_{uuid.uuid4().hex[:6]}@ex.com", "password": "Password@123", "role": "freelancer"},
    )
    assert f_reg.status_code == 200, f_reg.text
    f_hdr = {"X-Session-Token": f_reg.json()["token"]}

    mp_res = client.post(
        "/api/marketplace/projects",
        headers=c_hdr,
        json={
            "title": "Upload Test Project",
            "category": "Web Development",
            "skills": ["python", "fastapi"],
            "description": "Project used to test attachment uploads, permissions, and persistent storage.",
            "budget_min": 15000,
            "budget_max": 30000,
            "currency": "INR",
            "timeline_days": 14,
            "publish": True,
            "run_ai": False,
        },
    )
    assert mp_res.status_code == 200, mp_res.text
    return c_hdr, f_hdr, mp_res.json()["id"], c_reg.json()["user"]["id"]


def test_local_upload_download_and_legacy_row_compatibility(tmp_path, monkeypatch):
    c_hdr, f_hdr, mp_id, owner_id = _setup_client_and_project(tmp_path, monkeypatch)

    # Valid PDF upload succeeds
    pdf_bytes = b"%PDF-1.4\n1 0 obj <<>> endobj\ntrailer <<>>\n%%EOF"
    up = client.post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        headers=c_hdr,
        files={"file": ("brief.pdf", pdf_bytes, "application/pdf")},
    )
    assert up.status_code == 200, up.text
    att = up.json()["attachments"][0]
    fid = att["id"]

    # Owner downloads exact bytes with safe headers
    dl = client.get(f"/api/files/{fid}", headers=c_hdr)
    assert dl.status_code == 200
    assert dl.content == pdf_bytes
    assert dl.headers.get("x-content-type-options") == "nosniff"
    assert "attachment" in dl.headers.get("content-disposition", "")

    # Unrelated freelancer is forbidden
    assert client.get(f"/api/files/{fid}", headers=f_hdr).status_code == 403

    # Legacy row with storage_key=NULL still downloads cleanly from local disk
    with _connect() as conn:
        conn.execute("UPDATE uploaded_files SET storage_backend = 'local', storage_key = NULL WHERE id = ?", (fid,))
        conn.commit()
    dl_legacy = client.get(f"/api/files/{fid}", headers=c_hdr)
    assert dl_legacy.status_code == 200
    assert dl_legacy.content == pdf_bytes
    assert owner_id


def test_invalid_oversized_empty_and_permission_checks(tmp_path, monkeypatch):
    c_hdr, f_hdr, mp_id, _ = _setup_client_and_project(tmp_path, monkeypatch)
    monkeypatch.setenv("BRIEFREADY_MAX_UPLOAD_BYTES", "2048")

    # Unauthenticated (fresh cookieless client) -> 401
    assert TestClient(app).post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        files={"file": ("a.txt", b"hello", "text/plain")},
    ).status_code == 401

    # Non-existent project -> 404 (not 403)
    assert client.post(
        "/api/marketplace/projects/mp_does_not_exist/attachments",
        headers=c_hdr,
        files={"file": ("a.txt", b"hello", "text/plain")},
    ).status_code == 404

    # Non-owner freelancer -> 403 and no orphan uploaded_files row
    r_forbid = client.post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        headers=f_hdr,
        files={"file": ("a.txt", b"hello", "text/plain")},
    )
    assert r_forbid.status_code == 403
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM uploaded_files").fetchone()[0] == 0

    # Empty file -> 400
    assert client.post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        headers=c_hdr,
        files={"file": ("empty.txt", b"", "text/plain")},
    ).status_code == 400

    # Unsupported extension -> 400
    assert client.post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        headers=c_hdr,
        files={"file": ("evil.exe", b"MZ1234", "application/octet-stream")},
    ).status_code == 400

    # Forged PDF magic bytes -> 400
    assert client.post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        headers=c_hdr,
        files={"file": ("fake.pdf", b"NOT_A_PDF", "application/pdf")},
    ).status_code == 400

    # Oversized file -> 413
    assert client.post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        headers=c_hdr,
        files={"file": ("big.txt", b"x" * 3000, "text/plain")},
    ).status_code == 413


def test_vercel_missing_storage_config_returns_503_not_500(tmp_path, monkeypatch):
    c_hdr, _f_hdr, mp_id, _ = _setup_client_and_project(tmp_path, monkeypatch, upload_dir=False)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    # /api/health safely reports unconfigured storage
    h = client.get("/api/health").json()
    assert h["storage_backend"] == "unconfigured"
    assert h["storage_configured"] is False

    # Upload fails cleanly with 503 instead of Read-only file system 500
    res = client.post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        headers=c_hdr,
        files={"file": ("spec.txt", b"project notes", "text/plain")},
    )
    assert res.status_code == 503
    assert "persistent file storage" in res.json()["detail"].lower()
    assert "/var/task" not in res.text

    # Explicit invalid / mismatched backend overrides fail cleanly with 503
    monkeypatch.setenv("BRIEFREADY_STORAGE_BACKEND", "vercel_blob")
    with pytest.raises(UploadError) as exc1:
        get_storage_backend()
    assert exc1.value.status_code == 503

    monkeypatch.setenv("BRIEFREADY_STORAGE_BACKEND", "postgres")
    with pytest.raises(UploadError) as exc2:
        get_storage_backend()
    assert exc2.value.status_code == 503

    monkeypatch.setenv("BRIEFREADY_STORAGE_BACKEND", "local")
    with pytest.raises(UploadError) as exc3:
        get_storage_backend()
    assert exc3.value.status_code == 503

    monkeypatch.setenv("BRIEFREADY_STORAGE_BACKEND", "unknown_driver")
    with pytest.raises(UploadError) as exc4:
        get_storage_backend()
    assert exc4.value.status_code == 503


def test_readonly_filesystem_and_db_failure_cleanup(tmp_path, monkeypatch):
    c_hdr, _f_hdr, mp_id, _ = _setup_client_and_project(tmp_path, monkeypatch)

    # Simulated Vercel read-only filesystem OSError -> safe 503 without leaking path
    ro_err = OSError(errno.EROFS, "Read-only file system", "/var/task/uploads")
    with patch("pathlib.Path.write_bytes", side_effect=ro_err):
        res_ro = client.post(
            f"/api/marketplace/projects/{mp_id}/attachments",
            headers=c_hdr,
            files={"file": ("doc.txt", b"hello", "text/plain")},
        )
    assert res_ro.status_code == 503
    assert "/var/task" not in res_ro.text
    assert "read-only" not in res_ro.text.lower()

    # Simulated DB failure inside save_uploaded_file cleans up local file and hides internal error
    upload_dir = tmp_path / "uploads"
    before_files = set(upload_dir.glob("*")) if upload_dir.exists() else set()
    with patch("services.uploads._connect", side_effect=RuntimeError("db password=LEAKED")):
        res_db = client.post(
            f"/api/marketplace/projects/{mp_id}/attachments",
            headers=c_hdr,
            files={"file": ("doc.txt", b"hello", "text/plain")},
        )
    assert res_db.status_code == 500
    assert "LEAKED" not in res_db.text
    after_files = set(upload_dir.glob("*")) if upload_dir.exists() else set()
    assert after_files == before_files

    # Simulated attach_file_to_project failure rolls back uploaded_files row + disk file
    with patch("routers.marketplace_routes.attach_file_to_project", side_effect=RuntimeError("boom secret")):
        res_att = client.post(
            f"/api/marketplace/projects/{mp_id}/attachments",
            headers=c_hdr,
            files={"file": ("doc2.txt", b"hello world", "text/plain")},
        )
    assert res_att.status_code == 500
    assert "secret" not in res_att.text
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM uploaded_files").fetchone()[0] == 0
    assert (set(upload_dir.glob("*")) if upload_dir.exists() else set()) == before_files


def test_vercel_blob_backend_mocked_upload_download_and_failure(tmp_path, monkeypatch):
    c_hdr, _f_hdr, mp_id, _ = _setup_client_and_project(tmp_path, monkeypatch, upload_dir=False)
    secret_tok = "vercel_blob_rw_SECRET_TOKEN_XYZ"
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", secret_tok)
    monkeypatch.setenv("BRIEFREADY_STORAGE_BACKEND", "vercel_blob")
    assert get_storage_info() == {"storage_backend": "vercel_blob", "storage_configured": True}

    sample_bytes = b"%PDF-1.4\nMock Vercel Blob PDF\n%%EOF"
    fake_blob_url = "https://abc123.public.blob.vercel-storage.com/briefready/fil_mock.pdf"

    mock_http = MagicMock()
    put_resp = MagicMock(status_code=200)
    put_resp.json.return_value = {"url": fake_blob_url}
    get_resp = MagicMock(status_code=200, content=sample_bytes)
    mock_http.__enter__.return_value.put.return_value = put_resp
    mock_http.__enter__.return_value.get.return_value = get_resp

    with patch("services.uploads.httpx.Client", return_value=mock_http):
        up = client.post(
            f"/api/marketplace/projects/{mp_id}/attachments",
            headers=c_hdr,
            files={"file": ("proposal.pdf", sample_bytes, "application/pdf")},
        )
        assert up.status_code == 200, up.text
        fid = up.json()["attachments"][0]["id"]
        assert secret_tok not in up.text

        dl = client.get(f"/api/files/{fid}", headers=c_hdr)
        assert dl.status_code == 200
        assert dl.content == sample_bytes
        assert dl.headers.get("x-content-type-options") == "nosniff"
        assert secret_tok not in str(dl.headers)

    # Upstream network failure -> safe 502 without leaking token
    fail_http = MagicMock()
    fail_http.__enter__.return_value.put.side_effect = httpx.ConnectError("refused")
    with patch("services.uploads.httpx.Client", return_value=fail_http):
        r_fail = client.post(
            f"/api/marketplace/projects/{mp_id}/attachments",
            headers=c_hdr,
            files={"file": ("fail.txt", b"data", "text/plain")},
        )
    assert r_fail.status_code == 502
    assert secret_tok not in r_fail.text


# ---------- Live PostgreSQL Persistent Blob Test (skipped unless BRIEFREADY_TEST_DATABASE_URL is set) ----------

PG_TEST_URL = (os.getenv("BRIEFREADY_TEST_DATABASE_URL") or "").strip()


def test_pg_mp_sample_ecom_attachment_persistence_across_instances(monkeypatch):
    if not PG_TEST_URL:
        pytest.skip("Set BRIEFREADY_TEST_DATABASE_URL to run live PostgreSQL attachment tests.")
    reset_db_cache()
    monkeypatch.delenv("BRIEFREADY_DB_PATH", raising=False)
    monkeypatch.delenv("BRIEFREADY_UPLOAD_DIR", raising=False)
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    monkeypatch.setenv("BRIEFREADY_DB_BACKEND", "postgresql")
    monkeypatch.setenv("DATABASE_URL", PG_TEST_URL)
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", PG_TEST_URL)
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")
    monkeypatch.setenv("VERCEL", "1")  # Simulate Vercel serverless environment!
    try:
        init_db()
        assert get_storage_backend() == "postgres"
        h = client.get("/api/health").json()
        assert h["db_backend"] == "postgresql"
        assert h["storage_backend"] == "postgres"
        assert h["storage_configured"] is True

        # Demo client owns mp_sample_ecom
        c_login = client.post(
            "/api/auth/login",
            json={"email": "client@briefready.demo", "password": "Client@1234", "expected_role": "client"},
        )
        assert c_login.status_code == 200, c_login.text
        c_hdr = {"X-Session-Token": c_login.json()["token"]}

        payload = b"%PDF-1.4\nBriefReady Neon Postgres persistent attachment\n%%EOF"
        up = client.post(
            "/api/marketplace/projects/mp_sample_ecom/attachments",
            headers=c_hdr,
            files={"file": ("ecom_spec.pdf", payload, "application/pdf")},
        )
        assert up.status_code == 200, up.text
        fid = up.json()["attachments"][-1]["id"]

        # Simulate cold start / different Vercel serverless instance
        reset_db_cache()

        dl = client.get(f"/api/files/{fid}", headers=c_hdr)
        assert dl.status_code == 200
        assert dl.content == payload
        assert dl.headers.get("content-type", "").startswith("application/pdf")
        assert dl.headers.get("x-content-type-options") == "nosniff"

        # Non-owner freelancer cannot upload to mp_sample_ecom
        f_login = client.post(
            "/api/auth/login",
            json={"email": "freelancer@briefready.demo", "password": "Free@1234", "expected_role": "freelancer"},
        )
        f_hdr = {"X-Session-Token": f_login.json()["token"]}
        assert client.post(
            "/api/marketplace/projects/mp_sample_ecom/attachments",
            headers=f_hdr,
            files={"file": ("bad.txt", b"nope", "text/plain")},
        ).status_code == 403
        assert client.get(f"/api/files/{fid}", headers=f_hdr).status_code == 403
    finally:
        reset_db_cache()
