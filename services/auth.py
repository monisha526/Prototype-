"""Individual User, Freelancer, Client & Admin authentication service for BriefReady.

Security controls:
- Standard-library PBKDF2-HMAC-SHA256 with 600,000 iterations (OWASP 2023+ recommendation).
- Backward-compatible verification for legacy 120,000-iteration 3-part hashes, with
  transparent automatic re-hashing to 600,000 on successful login.
- SQLite-backed opaque session tokens with expiration and revocation.
- Demo accounts are NEVER created unless BRIEFREADY_DEMO_MODE=1.
- Admin accounts are created only via CLI (`scripts/create_admin.py`) or demo mode.
- SHA-256-hashed, single-use, expiring tokens for email verification and password reset.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from schemas import AuthResponse, UserProfile, UserRole
from services.database import _connect, _utc_now, is_integrity_error
from services.email_service import get_public_base_url, send_email

PBKDF2_ITERATIONS = 600_000
LEGACY_PBKDF2_ITERATIONS = 120_000
SESSION_TTL_DAYS = 7
SESSION_COOKIE_NAME = "briefready_session"
SESSION_MAX_AGE_SECONDS = SESSION_TTL_DAYS * 86400
EMAIL_VERIFY_TTL_MINUTES = 60 * 24  # 24 hours
PASSWORD_RESET_TTL_MINUTES = 30

DEMO_ACCOUNT_DEFS = (
    ("usr_demo_team", "user@briefready.demo", "Demo Developer", "user", "User@1234", "User / Team"),
    ("usr_demo_free", "freelancer@briefready.demo", "Priya Nair", "freelancer", "Free@1234", "Freelancer"),
    ("usr_demo_client", "client@briefready.demo", "Demo Client", "client", "Client@1234", "Client"),
    ("usr_demo_owner", "owner@briefready.demo", "Demo Project Owner", "project_owner", "Owner@1234", "Project Owner"),
)

PUBLIC_DEMO_ACCOUNT_EMAILS = (
    "user@briefready.demo",
    "freelancer@briefready.demo",
    "client@briefready.demo",
    "owner@briefready.demo",
)


class AuthError(Exception):
    """Raised for authentication / registration errors."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def is_demo_mode() -> bool:
    return (os.getenv("BRIEFREADY_DEMO_MODE") or "").strip().lower() in ("1", "true", "yes")


def hash_password(password: str, salt: Optional[str] = None, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Return 'pbkdf2_sha256$<iterations>$<salt>$<hex_digest>'."""
    salt_val = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_val.encode("utf-8"),
        int(iterations),
    )
    return f"pbkdf2_sha256${int(iterations)}${salt_val}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification against 4-part (current) or legacy 3-part (120k) PBKDF2 hashes."""
    parts = (stored_hash or "").split("$")
    if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
        _, iter_str, salt_val, expected_hex = parts
        try:
            iters = int(iter_str)
            if iters < 10_000 or iters > 10_000_000:
                return False
        except ValueError:
            return False
    elif len(parts) == 3 and parts[0] == "pbkdf2_sha256":
        _, salt_val, expected_hex = parts
        iters = LEGACY_PBKDF2_ITERATIONS
    else:
        return False

    candidate = hashlib.pbkdf2_hmac(
        "sha256",
        (password or "").encode("utf-8"),
        salt_val.encode("utf-8"),
        iters,
    ).hex()
    return hmac.compare_digest(candidate, expected_hex)


def password_needs_rehash(stored_hash: str) -> bool:
    parts = (stored_hash or "").split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return True
    try:
        return int(parts[1]) < PBKDF2_ITERATIONS
    except ValueError:
        return True


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def _create_session(conn, user_id: str, role: UserRole) -> AuthResponse:
    token = secrets.token_urlsafe(32)
    now_dt = datetime.now(timezone.utc).replace(microsecond=0)
    expires_dt = now_dt + timedelta(days=SESSION_TTL_DAYS)
    conn.execute(
        """
        INSERT INTO sessions (token, user_id, role, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (token, user_id, role, now_dt.isoformat(), expires_dt.isoformat()),
    )
    row = conn.execute(
        "SELECT id, email, full_name, role, COALESCE(email_verified, 0) AS email_verified, created_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    profile = UserProfile(
        id=row["id"],
        email=row["email"],
        full_name=row["full_name"],
        role=row["role"],
        email_verified=bool(row["email_verified"]),
        created_at=row["created_at"],
    )
    return AuthResponse(token=token, user=profile, expires_at=expires_dt.isoformat())


def _create_email_token(conn, user_id: str, purpose: str, ttl_minutes: int) -> str:
    """Create a single-use expiring token, store only its SHA-256 hash, and invalidate older unused tokens."""
    now_dt = datetime.now(timezone.utc).replace(microsecond=0)
    expires_dt = now_dt + timedelta(minutes=ttl_minutes)
    raw_token = secrets.token_urlsafe(32)
    tok_hash = _hash_token(raw_token)
    conn.execute(
        "DELETE FROM email_tokens WHERE user_id = ? AND purpose = ? AND used_at IS NULL",
        (user_id, purpose),
    )
    conn.execute(
        """
        INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at, used_at, created_at)
        VALUES (?, ?, ?, ?, NULL, ?)
        """,
        (tok_hash, user_id, purpose, expires_dt.isoformat(), now_dt.isoformat()),
    )
    return raw_token


def _send_verification_email(email: str, full_name: str, raw_token: str) -> Dict[str, object]:
    link = f"{get_public_base_url()}/?verify_token={raw_token}"
    body = (
        f"Hi {full_name},\n\n"
        "Please verify your BriefReady email address by opening this link (valid for 24 hours):\n"
        f"{link}\n\n"
        f"Verification token: {raw_token}\n\n"
        "If you did not create this account, you can ignore this message."
    )
    return send_email(email, "Verify your BriefReady email address", body, kind="verify_email")


def _send_reset_email(email: str, full_name: str, raw_token: str) -> Dict[str, object]:
    link = f"{get_public_base_url()}/?reset_token={raw_token}"
    body = (
        f"Hi {full_name},\n\n"
        "We received a request to reset your BriefReady password (valid for 30 minutes):\n"
        f"{link}\n\n"
        f"Reset token: {raw_token}\n\n"
        "If you did not request a password reset, you can safely ignore this message."
    )
    return send_email(email, "Reset your BriefReady password", body, kind="reset_password")


def seed_demo_accounts() -> None:
    """Seed non-admin demo accounts ONLY when BRIEFREADY_DEMO_MODE=1."""
    if not is_demo_mode():
        return
    candidates = [d for d in DEMO_ACCOUNT_DEFS if d[3] != "admin"]
    if not candidates:
        return
    placeholders = ",".join("?" for _ in candidates)
    with _connect() as conn:
        existing_emails = {
            row["email"]
            for row in conn.execute(
                f"SELECT email FROM users WHERE email IN ({placeholders})",
                [d[1] for d in candidates],
            ).fetchall()
        }
    missing = [d for d in candidates if d[1] not in existing_emails]
    if not missing:
        return
    # Hash passwords outside the SQLite write transaction so concurrent cold-start requests do not stall on locks.
    now = _utc_now()
    rows_to_insert = [
        (uid, email, full_name, role, hash_password(raw_pw), now, now)
        for uid, email, full_name, role, raw_pw, _label in missing
    ]
    with _connect() as conn:
        conn.executemany(
            """
            INSERT INTO users (id, email, full_name, role, password_hash, is_suspended, email_verified, email_verified_at, created_at)
            VALUES (?, ?, ?, ?, ?, 0, 1, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            rows_to_insert,
        )
        conn.commit()


def list_demo_accounts_public() -> List[Dict[str, str]]:
    """Expose non-admin demo login presets ONLY when BRIEFREADY_DEMO_MODE=1."""
    if not is_demo_mode():
        return []
    return [
        {"label": label, "email": email, "password": raw_pw, "role": role}
        for _uid, email, _full_name, role, raw_pw, label in DEMO_ACCOUNT_DEFS
        if role != "admin" and email in PUBLIC_DEMO_ACCOUNT_EMAILS
    ]


def create_admin_account(full_name: str, email: str, password: str) -> UserProfile:
    """Create a production administrator account via CLI (never exposed via HTTP)."""
    from services.database import init_db

    init_db()
    norm_email = _normalize_email(email)
    clean_name = (full_name or "Platform Admin").strip()
    if "@" not in norm_email or "." not in norm_email.split("@")[-1]:
        raise AuthError(400, "Please enter a valid admin email address.")
    if len(password or "") < 10:
        raise AuthError(400, "Admin password must be at least 10 characters long.")

    now = _utc_now()
    user_id = f"usr_adm_{uuid.uuid4().hex[:10]}"
    pw_hash = hash_password(password)
    with _connect() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (norm_email,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE users
                SET full_name = ?, role = 'admin', password_hash = ?, is_suspended = 0,
                    email_verified = 1, email_verified_at = COALESCE(email_verified_at, ?)
                WHERE id = ?
                """,
                (clean_name, pw_hash, now, existing["id"]),
            )
            user_id = existing["id"]
        else:
            conn.execute(
                """
                INSERT INTO users (id, email, full_name, role, password_hash, is_suspended, email_verified, email_verified_at, created_at)
                VALUES (?, ?, ?, 'admin', ?, 0, 1, ?, ?)
                """,
                (user_id, norm_email, clean_name, pw_hash, now, now),
            )
        conn.commit()
        row = conn.execute(
            "SELECT id, email, full_name, role, COALESCE(email_verified, 0) AS email_verified, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return UserProfile(
        id=row["id"],
        email=row["email"],
        full_name=row["full_name"],
        role=row["role"],
        email_verified=bool(row["email_verified"]),
        created_at=row["created_at"],
    )


def is_freelancer_like(role: Optional[str]) -> bool:
    return role in ("user", "freelancer")


def is_client_like(role: Optional[str]) -> bool:
    return role in ("client", "project_owner")


def register_user(full_name: str, email: str, password: str, role: UserRole) -> AuthResponse:
    """Create a new individual User/Team, Freelancer, Client, or Project Owner account and return an active session."""
    from services.database import init_db

    init_db()
    norm_email = _normalize_email(email)
    clean_name = (full_name or "").strip()
    if len(clean_name) < 2:
        raise AuthError(400, "Please enter your full name (at least 2 characters).")
    if "@" not in norm_email or "." not in norm_email.split("@")[-1]:
        raise AuthError(400, "Please enter a valid email address.")
    if len(password or "") < 8:
        raise AuthError(400, "Password must be at least 8 characters long.")
    if role == "admin":
        raise AuthError(403, "Admin accounts cannot be created through public registration.")
    if role not in ("user", "freelancer", "client", "project_owner"):
        raise AuthError(400, "Self-registration is allowed for 'user', 'freelancer', 'client', or 'project_owner' roles only.")

    user_id = f"usr_{uuid.uuid4().hex[:12]}"
    now = _utc_now()
    pw_hash = hash_password(password)
    try:
        with _connect() as conn:
            existing = conn.execute("SELECT id FROM users WHERE email = ?", (norm_email,)).fetchone()
            if existing:
                raise AuthError(409, "An account with this email already exists. Please sign in instead.")

            conn.execute(
                """
                INSERT INTO users (id, email, full_name, role, password_hash, is_suspended, email_verified, email_verified_at, created_at)
                VALUES (?, ?, ?, ?, ?, 0, 0, NULL, ?)
                """,
                (user_id, norm_email, clean_name, role, pw_hash, now),
            )
            if role in ("freelancer", "user"):
                conn.execute(
                    """
                    INSERT INTO freelancer_profiles (user_id, headline, bio, category, skills_json, updated_at)
                    VALUES (?, ?, '', 'Web Development', '[]', ?)
                    ON CONFLICT(user_id) DO NOTHING
                    """,
                    (user_id, f"{clean_name} — Freelance Specialist", now),
                )
            verify_tok = _create_email_token(conn, user_id, "verify_email", EMAIL_VERIFY_TTL_MINUTES)
            auth = _create_session(conn, user_id, role)
            conn.commit()
    except Exception as exc:
        if isinstance(exc, AuthError):
            raise
        if is_integrity_error(exc):
            raise AuthError(409, "An account with this email already exists. Please sign in instead.") from exc
        raise
    _send_verification_email(norm_email, clean_name, verify_tok)
    return auth


def authenticate_user(
    email: str,
    password: str,
    expected_role: Optional[UserRole] = None,
) -> AuthResponse:
    """Authenticate an individual account with strict role matching, upgrade legacy PBKDF2 hashes, and issue a session token."""
    from services.database import init_db

    init_db()
    norm_email = _normalize_email(email)
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT id, email, full_name, role, password_hash, COALESCE(is_suspended, 0) AS is_suspended,
                   COALESCE(email_verified, 0) AS email_verified, created_at
            FROM users
            WHERE email = ?
            """,
            (norm_email,),
        ).fetchone()
        if not row or not verify_password(password or "", row["password_hash"]):
            raise AuthError(401, "Invalid email or password.")
        if row["is_suspended"]:
            raise AuthError(403, "This account has been suspended by an administrator.")
        if expected_role and row["role"] != expected_role:
            tab_map = {
                "user": "User / Team Login",
                "freelancer": "Freelancer Login",
                "client": "Client Login",
                "project_owner": "Project Owner Login",
                "admin": "Admin / Moderation Login",
            }
            actual_label = tab_map.get(row["role"], row["role"])
            raise AuthError(
                403,
                f"Role mismatch: this account is registered as '{row['role']}'. Please use the {actual_label} portal.",
            )
        # Transparently upgrade legacy 120k hashes to 600k iterations on login
        if password_needs_rehash(row["password_hash"]):
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (hash_password(password), row["id"]),
            )
        auth = _create_session(conn, row["id"], row["role"])
        conn.commit()
    return auth


def request_email_verification(user: UserProfile) -> Dict[str, object]:
    from services.database import init_db

    init_db()
    if user.email_verified:
        return {"sent": False, "already_verified": True, "message": "Email is already verified."}
    with _connect() as conn:
        raw_tok = _create_email_token(conn, user.id, "verify_email", EMAIL_VERIFY_TTL_MINUTES)
        conn.commit()
    send_res = _send_verification_email(user.email, user.full_name, raw_tok)
    if send_res.get("sent"):
        return {"sent": True, "provider": send_res["provider"], "message": "Verification email sent. Check your inbox."}
    return {
        "sent": False,
        "provider": send_res.get("provider", "disabled"),
        "message": send_res.get("reason", "Email provider is not configured."),
    }


def confirm_email_verification(raw_token: str) -> Dict[str, object]:
    from services.database import init_db

    init_db()
    tok_hash = _hash_token(raw_token.strip())
    now_iso = _utc_now()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT token_hash, user_id, expires_at, used_at
            FROM email_tokens
            WHERE token_hash = ? AND purpose = 'verify_email'
            """,
            (tok_hash,),
        ).fetchone()
        if not row or row["used_at"] is not None:
            raise AuthError(400, "Invalid or already used verification link.")
        if row["expires_at"] <= now_iso:
            raise AuthError(400, "Verification link has expired. Request a new one.")
        conn.execute(
            "UPDATE email_tokens SET used_at = ? WHERE token_hash = ?",
            (now_iso, tok_hash),
        )
        conn.execute(
            "UPDATE users SET email_verified = 1, email_verified_at = ? WHERE id = ?",
            (now_iso, row["user_id"]),
        )
        conn.commit()
    return {"verified": True, "message": "Your email address has been verified."}


def request_password_reset(email: str) -> Dict[str, object]:
    """Always returns a generic response to prevent account email enumeration."""
    from services.database import init_db

    init_db()
    norm_email = _normalize_email(email)
    generic_msg = "If an account exists for that email address, password reset instructions have been prepared."
    email_sent = False
    provider = "disabled"
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, email, full_name, COALESCE(is_suspended, 0) AS is_suspended FROM users WHERE email = ?",
            (norm_email,),
        ).fetchone()
        if row and not row["is_suspended"]:
            raw_tok = _create_email_token(conn, row["id"], "reset_password", PASSWORD_RESET_TTL_MINUTES)
            conn.commit()
            res = _send_reset_email(row["email"], row["full_name"], raw_tok)
            email_sent = bool(res.get("sent"))
            provider = str(res.get("provider", "disabled"))
    return {"accepted": True, "email_configured": provider != "disabled" or email_sent, "message": generic_msg}


def reset_password_with_token(raw_token: str, new_password: str) -> Dict[str, object]:
    from services.database import init_db

    init_db()
    if len(new_password or "") < 8:
        raise AuthError(400, "New password must be at least 8 characters long.")
    tok_hash = _hash_token(raw_token.strip())
    now_iso = _utc_now()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT token_hash, user_id, expires_at, used_at
            FROM email_tokens
            WHERE token_hash = ? AND purpose = 'reset_password'
            """,
            (tok_hash,),
        ).fetchone()
        if not row or row["used_at"] is not None:
            raise AuthError(400, "Invalid or already used password reset link.")
        if row["expires_at"] <= now_iso:
            raise AuthError(400, "Password reset link has expired. Request a new one.")
        conn.execute(
            "UPDATE email_tokens SET used_at = ? WHERE token_hash = ?",
            (now_iso, tok_hash),
        )
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(new_password), row["user_id"]),
        )
        # Revoke all existing sessions after password reset!
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
        conn.commit()
    return {"reset": True, "message": "Password reset successfully. Please sign in with your new password."}


def extract_session_token(
    x_session_token: Optional[str] = None,
    authorization: Optional[str] = None,
    cookie_token: Optional[str] = None,
    api_token: str = "",
) -> Optional[str]:
    """Extract session token from X-Session-Token header, Bearer header (if not API token), or cookie."""
    if x_session_token and x_session_token.strip():
        return x_session_token.strip()
    if authorization and authorization.startswith("Bearer "):
        tok = authorization[len("Bearer "):].strip()
        if tok and (not api_token or not hmac.compare_digest(tok, api_token)):
            return tok
    if cookie_token and cookie_token.strip():
        return cookie_token.strip()
    return None


def lookup_session_status(token: Optional[str]) -> tuple[str, Optional[UserProfile]]:
    """Validate a session token and distinguish missing, expired, invalid, and suspended states.

    Returns (status, profile) where status is one of:
    'ok', 'missing', 'expired', 'invalid', 'suspended'.
    """
    if not token or not token.strip():
        return "missing", None
    from services.database import init_db

    init_db()
    clean_tok = token.strip()
    now_iso = _utc_now()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.email, u.full_name, u.role, COALESCE(u.is_suspended, 0) AS is_suspended,
                   COALESCE(u.email_verified, 0) AS email_verified, u.created_at, s.expires_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (clean_tok,),
        ).fetchone()
        if not row:
            return "invalid", None
        if row["is_suspended"]:
            return "suspended", None
        if row["expires_at"] <= now_iso:
            conn.execute("DELETE FROM sessions WHERE token = ?", (clean_tok,))
            conn.commit()
            return "expired", None
        return "ok", UserProfile(
            id=row["id"],
            email=row["email"],
            full_name=row["full_name"],
            role=row["role"],
            email_verified=bool(row["email_verified"]),
            created_at=row["created_at"],
        )


def get_user_by_token(token: Optional[str]) -> Optional[UserProfile]:
    """Validate a session token and return its UserProfile if active, unexpired, and not suspended."""
    status, profile = lookup_session_status(token)
    return profile if status == "ok" else None


def revoke_session(token: Optional[str]) -> bool:
    if not token:
        return False
    from services.database import init_db

    init_db()
    with _connect() as conn:
        cur = conn.execute("DELETE FROM sessions WHERE token = ?", (token.strip(),))
        conn.commit()
        return cur.rowcount > 0
