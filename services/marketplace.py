"""Marketplace service: Freelancer profiles, Projects, Proposals, Hiring & Explainable AI Matching."""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from schemas import UserProfile
from services.database import _connect, _utc_now, init_db


class MarketplaceError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


CATEGORIES = [
    "Web Development",
    "Mobile App",
    "UI/UX Design",
    "E-commerce",
    "AI & Automation",
    "Backend & API",
    "Digital Marketing",
    "Content & Writing",
]


def _notify(conn, user_id: str, category: str, title: str, message: str, link_view: str = "marketplace", ref_id: str = "") -> None:
    conn.execute(
        """
        INSERT INTO platform_notifications (user_id, category, title, message, link_view, ref_id, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (user_id, category, title, message, link_view, ref_id, _utc_now()),
    )


def seed_marketplace_data() -> None:
    """Seed realistic sample freelancer profiles & open marketplace projects if empty."""
    now = _utc_now()
    with _connect() as conn:
        prof_seeds = [
            (
                "usr_demo_free",
                "Full-Stack React, FastAPI & Razorpay Specialist",
                "6 years building e-commerce stores, booking SaaS apps, and payment integrations across India & global clients.",
                "Web Development",
                ["react", "python", "fastapi", "razorpay", "postgresql", "ecommerce", "admin dashboard", "rest api"],
                6,
                1200.0,
                "INR",
                "available",
                [
                    {"title": "Multi-Clinic Dental SaaS", "summary": "Appointment booking with Razorpay checkout and CSV reports.", "url": ""},
                    {"title": "D2C Apparel Storefront", "summary": "Custom cart, order tracking, GST invoicing, and admin panel.", "url": ""},
                ],
                [{"title": "AWS Certified Developer – Associate", "issuer": "Amazon Web Services", "year": "2024"}],
            ),
            (
                "usr_demo_free2",
                "UI/UX Designer & Flutter Mobile App Engineer",
                "4 years shipping clean mobile apps, responsive web dashboards, and high-conversion Figma design systems.",
                "Mobile App",
                ["flutter", "figma", "ui/ux", "firebase", "android", "ios", "delivery tracking", "google maps", "whatsapp api"],
                4,
                950.0,
                "INR",
                "available",
                [
                    {"title": "Hyperlocal Grocery Delivery App", "summary": "Live order updates, driver app, and WhatsApp alerts.", "url": ""},
                    {"title": "Home Bakery Ordering UI", "summary": "Mobile-first catalog and one-tap UPI checkout flow.", "url": ""},
                ],
                [{"title": "Google UX Design Professional Certificate", "issuer": "Google", "year": "2025"}],
            ),
            (
                "usr_demo_team",
                "AI Automation & Full-Stack Marketplace Architect",
                "Builds LLM-powered web platforms, FastAPI backends, SQLite/PostgreSQL schemas, and voice assistants.",
                "AI & Automation",
                ["python", "fastapi", "openai", "gemini", "javascript", "sqlite", "websockets", "stripe", "razorpay"],
                5,
                1400.0,
                "INR",
                "limited",
                [
                    {"title": "BriefReady AI Scoping Platform", "summary": "Requirement verification, multilingual Q&A, and voice assistant.", "url": ""},
                ],
                [{"title": "DeepLearning.AI Generative AI Specialization", "issuer": "DeepLearning.AI", "year": "2025"}],
            ),
        ]
        for (uid, headline, bio, cat, skills, exp, rate, curr, avail, portfolio, certs) in prof_seeds:
            user_exists = conn.execute("SELECT id FROM users WHERE id = ?", (uid,)).fetchone()
            if not user_exists:
                continue
            exists = conn.execute("SELECT user_id FROM freelancer_profiles WHERE user_id = ?", (uid,)).fetchone()
            if not exists:
                conn.execute(
                    """
                    INSERT INTO freelancer_profiles (
                        user_id, headline, bio, category, skills_json, experience_years,
                        hourly_rate, currency, availability, portfolio_json, certificates_json,
                        rating_avg, completed_count, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?)
                    """,
                    (
                        uid, headline, bio, cat, json.dumps(skills), exp, rate, curr,
                        avail, json.dumps(portfolio), json.dumps(certs), now,
                    ),
                )

        proj_count = conn.execute("SELECT COUNT(*) FROM marketplace_projects").fetchone()[0]
        if proj_count == 0 and conn.execute("SELECT id FROM users WHERE id='usr_demo_client'").fetchone():
            samples = [
                (
                    "mp_sample_ecom",
                    "usr_demo_client",
                    "E-commerce Store with Razorpay & Admin Dashboard",
                    "E-commerce",
                    ["react", "python", "fastapi", "razorpay", "admin dashboard"],
                    "Need a clean e-commerce website with customer login, product catalog, Razorpay checkout, GST invoicing, and an admin dashboard to manage orders. Timeline: 3 weeks. Please share milestone breakdown.",
                    25000.0, 55000.0, "INR", 21, "open",
                ),
                (
                    "mp_sample_salon",
                    "usr_demo_client",
                    "Dental & Salon Appointment Booking Portal",
                    "Web Development",
                    ["react", "fastapi", "razorpay", "ui/ux", "rest api"],
                    "Looking for a responsive web app where customers can browse available slots, book appointments, pay consultation fees online, and get email/WhatsApp reminders. Includes staff schedule dashboard.",
                    30000.0, 60000.0, "INR", 28, "open",
                ),
                (
                    "mp_sample_mobile",
                    "usr_demo_client",
                    "Grocery Delivery Mobile App & Order Tracking",
                    "Mobile App",
                    ["flutter", "google maps", "whatsapp api", "delivery tracking", "ui/ux"],
                    "Build a customer grocery ordering mobile app with product categories, UPI checkout, order status tracking, and WhatsApp notifications. UI mockups needed before dev starts.",
                    40000.0, 85000.0, "INR", 35, "open",
                ),
            ]
            for (pid, cid, title, cat, skills, desc, bmin, bmax, curr, days, status) in samples:
                conn.execute(
                    """
                    INSERT INTO marketplace_projects (
                        id, client_id, title, category, skills_json, description,
                        budget_min, budget_max, currency, timeline_days, status,
                        analysis_json, attachments_json, is_sample, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, '[]', 1, ?, ?)
                    """,
                    (pid, cid, title, cat, json.dumps(skills), desc, bmin, bmax, curr, days, status, now, now),
                )
        conn.commit()


def _profile_row_to_dict(row) -> Dict[str, Any]:
    return {
        "user_id": row["user_id"],
        "full_name": row["full_name"] if "full_name" in row.keys() else "",
        "email": row["email"] if "email" in row.keys() else "",
        "headline": row["headline"],
        "bio": row["bio"],
        "category": row["category"],
        "skills": json.loads(row["skills_json"] or "[]"),
        "experience_years": row["experience_years"],
        "hourly_rate": row["hourly_rate"],
        "currency": row["currency"],
        "availability": row["availability"],
        "portfolio": json.loads(row["portfolio_json"] or "[]"),
        "certificates": json.loads(row["certificates_json"] or "[]"),
        "rating_avg": round(float(row["rating_avg"] or 0), 2),
        "completed_count": int(row["completed_count"] or 0),
        "updated_at": row["updated_at"],
    }


def _project_row_to_dict(row, include_analysis: bool = True) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": row["id"],
        "client_id": row["client_id"],
        "client_name": row["client_name"] if "client_name" in row.keys() else "",
        "title": row["title"],
        "category": row["category"],
        "skills": json.loads(row["skills_json"] or "[]"),
        "description": row["description"],
        "budget_min": row["budget_min"],
        "budget_max": row["budget_max"],
        "currency": row["currency"],
        "timeline_days": row["timeline_days"],
        "status": row["status"],
        "attachments": json.loads(row["attachments_json"] or "[]"),
        "hired_freelancer_id": row["hired_freelancer_id"],
        "hired_freelancer_name": row["hired_name"] if "hired_name" in row.keys() else None,
        "hired_proposal_id": row["hired_proposal_id"],
        "proposal_count": int(row["proposal_count"]) if "proposal_count" in row.keys() else 0,
        "is_sample": bool(row["is_sample"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if include_analysis:
        data["analysis"] = json.loads(row["analysis_json"]) if row["analysis_json"] else None
    return data


def _proposal_row_to_dict(row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "project_title": row["project_title"] if "project_title" in row.keys() else "",
        "project_status": row["project_status"] if "project_status" in row.keys() else "",
        "freelancer_id": row["freelancer_id"],
        "freelancer_name": row["freelancer_name"] if "freelancer_name" in row.keys() else "",
        "freelancer_headline": row["headline"] if "headline" in row.keys() else "",
        "freelancer_skills": json.loads(row["skills_json"] or "[]") if "skills_json" in row.keys() and row["skills_json"] else [],
        "freelancer_rating": round(float(row["rating_avg"] or 0), 2) if "rating_avg" in row.keys() else 0.0,
        "cover_letter": row["cover_letter"],
        "quote_amount": row["quote_amount"],
        "currency": row["currency"],
        "delivery_days": row["delivery_days"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_freelancer_profile(user_id: str) -> Dict[str, Any]:
    init_db()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT p.*, u.full_name, u.email
            FROM freelancer_profiles p
            JOIN users u ON u.id = p.user_id
            WHERE p.user_id = ?
            """,
            (user_id,),
        ).fetchone()
        if not row:
            u = conn.execute("SELECT id, full_name, email FROM users WHERE id = ?", (user_id,)).fetchone()
            if not u:
                raise MarketplaceError(404, "User not found.")
            return {
                "user_id": u["id"],
                "full_name": u["full_name"],
                "email": u["email"],
                "headline": "",
                "bio": "",
                "category": "Web Development",
                "skills": [],
                "experience_years": 0,
                "hourly_rate": 0,
                "currency": "INR",
                "availability": "available",
                "portfolio": [],
                "certificates": [],
                "rating_avg": 0.0,
                "completed_count": 0,
                "updated_at": _utc_now(),
            }
        return _profile_row_to_dict(row)


def upsert_freelancer_profile(user: UserProfile, payload: Dict[str, Any]) -> Dict[str, Any]:
    init_db()
    if user.role not in ("freelancer", "user", "admin"):
        raise MarketplaceError(403, "Only Freelancer / User accounts can edit a freelancer profile.")
    skills = [str(s).strip().lower() for s in (payload.get("skills") or []) if str(s).strip()]
    portfolio = [p for p in (payload.get("portfolio") or []) if isinstance(p, dict) and p.get("title")]
    certs = [c for c in (payload.get("certificates") or []) if isinstance(c, dict) and c.get("title")]
    now = _utc_now()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO freelancer_profiles (
                user_id, headline, bio, category, skills_json, experience_years,
                hourly_rate, currency, availability, portfolio_json, certificates_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                headline=excluded.headline,
                bio=excluded.bio,
                category=excluded.category,
                skills_json=excluded.skills_json,
                experience_years=excluded.experience_years,
                hourly_rate=excluded.hourly_rate,
                currency=excluded.currency,
                availability=excluded.availability,
                portfolio_json=excluded.portfolio_json,
                certificates_json=excluded.certificates_json,
                updated_at=excluded.updated_at
            """,
            (
                user.id,
                str(payload.get("headline") or "").strip()[:160],
                str(payload.get("bio") or "").strip()[:2000],
                str(payload.get("category") or "Web Development").strip()[:80],
                json.dumps(skills[:25]),
                max(0, int(payload.get("experience_years") or 0)),
                max(0.0, float(payload.get("hourly_rate") or 0)),
                str(payload.get("currency") or "INR").strip().upper()[:8],
                str(payload.get("availability") or "available").strip()[:24],
                json.dumps(portfolio[:12]),
                json.dumps(certs[:12]),
                now,
            ),
        )
        conn.commit()
    return get_freelancer_profile(user.id)


def list_freelancers(q: str = "", category: str = "", skill: str = "") -> List[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT p.*, u.full_name, u.email
            FROM freelancer_profiles p
            JOIN users u ON u.id = p.user_id
            WHERE COALESCE(u.is_suspended, 0) = 0
            ORDER BY p.rating_avg DESC, p.completed_count DESC, p.experience_years DESC
            """
        ).fetchall()
    out = []
    q_low, c_low, s_low = (q or "").lower().strip(), (category or "").lower().strip(), (skill or "").lower().strip()
    for r in rows:
        item = _profile_row_to_dict(r)
        if c_low and item["category"].lower() != c_low:
            continue
        if s_low and not any(s_low in sk for sk in item["skills"]):
            continue
        if q_low and q_low not in f"{item['full_name']} {item['headline']} {item['bio']} {' '.join(item['skills'])}".lower():
            continue
        out.append(item)
    return out


def create_marketplace_project(user: UserProfile, payload: Dict[str, Any]) -> Dict[str, Any]:
    init_db()
    if user.role not in ("client", "admin"):
        raise MarketplaceError(403, "Only Client accounts can create marketplace projects.")
    title = str(payload.get("title") or "").strip()
    desc = str(payload.get("description") or "").strip()
    if len(title) < 4:
        raise MarketplaceError(400, "Project title must be at least 4 characters.")
    if len(desc) < 20:
        raise MarketplaceError(400, "Project description must be at least 20 characters.")

    bmin = max(0.0, float(payload.get("budget_min") or 0))
    bmax = max(bmin, float(payload.get("budget_max") or bmin))
    status = "open" if payload.get("publish", True) else "draft"
    skills = [str(s).strip().lower() for s in (payload.get("skills") or []) if str(s).strip()]
    attachments = payload.get("attachments") or []

    analysis_json = None
    if payload.get("run_ai_analysis", True):
        from services.analyzer import AnalysisInputError, analyze_brief
        try:
            res = analyze_brief(desc, title)
            analysis_json = res.model_dump_json()
        except AnalysisInputError:
            analysis_json = None

    pid = f"mp_{uuid.uuid4().hex[:10]}"
    now = _utc_now()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO marketplace_projects (
                id, client_id, title, category, skills_json, description,
                budget_min, budget_max, currency, timeline_days, status,
                analysis_json, attachments_json, is_sample, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                pid, user.id, title,
                str(payload.get("category") or "Web Development").strip()[:80],
                json.dumps(skills[:20]), desc, bmin, bmax,
                str(payload.get("currency") or "INR").strip().upper()[:8],
                max(1, int(payload.get("timeline_days") or 14)),
                status, analysis_json, json.dumps(attachments), now, now,
            ),
        )
        conn.commit()
    return get_marketplace_project(pid, viewer=user)


def get_marketplace_project(project_id: str, viewer: Optional[UserProfile] = None, require_participant: bool = False) -> Dict[str, Any]:
    init_db()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT mp.*, u.full_name AS client_name,
                   hf.full_name AS hired_name,
                   (SELECT COUNT(*) FROM proposals pr WHERE pr.project_id = mp.id AND pr.status != 'withdrawn') AS proposal_count
            FROM marketplace_projects mp
            JOIN users u ON u.id = mp.client_id
            LEFT JOIN users hf ON hf.id = mp.hired_freelancer_id
            WHERE mp.id = ?
            """,
            (project_id,),
        ).fetchone()
        if not row:
            raise MarketplaceError(404, "Marketplace project not found.")
        is_participant = bool(
            viewer
            and (
                viewer.role == "admin"
                or row["client_id"] == viewer.id
                or row["hired_freelancer_id"] == viewer.id
            )
        )
        if row["status"] in ("draft", "cancelled") and not is_participant:
            raise MarketplaceError(403 if viewer else 401, "You do not have access to this project.")
        if require_participant and not is_participant:
            raise MarketplaceError(403 if viewer else 401, "Only the project owner, hired freelancer, or admin may access this.")
        data = _project_row_to_dict(row, include_analysis=is_participant)
        if not is_participant:
            data["attachments"] = []
            data["analysis"] = None
        return data


def list_marketplace_projects(
    q: str = "",
    category: str = "",
    skill: str = "",
    min_budget: float = 0,
    max_budget: float = 0,
    status: str = "",
    client_id: str = "",
    hired_freelancer_id: str = "",
    viewer: Optional[UserProfile] = None,
) -> List[Dict[str, Any]]:
    init_db()
    sql = """
        SELECT mp.*, u.full_name AS client_name,
               hf.full_name AS hired_name,
               (SELECT COUNT(*) FROM proposals pr WHERE pr.project_id = mp.id AND pr.status != 'withdrawn') AS proposal_count
        FROM marketplace_projects mp
        JOIN users u ON u.id = mp.client_id
        LEFT JOIN users hf ON hf.id = mp.hired_freelancer_id
        WHERE 1=1
    """
    params: List[Any] = []
    can_see_private = bool(
        viewer
        and (
            viewer.role == "admin"
            or (client_id and client_id == viewer.id)
        )
    )
    if status:
        if status in ("draft", "cancelled") and not can_see_private:
            return []
        sql += " AND mp.status = ?"
        params.append(status)
    elif not can_see_private and not (hired_freelancer_id and viewer and hired_freelancer_id == viewer.id):
        sql += " AND mp.status = 'open'"

    if client_id:
        sql += " AND mp.client_id = ?"
        params.append(client_id)
    if hired_freelancer_id:
        sql += " AND mp.hired_freelancer_id = ?"
        params.append(hired_freelancer_id)
    if category:
        sql += " AND lower(mp.category) = ?"
        params.append(category.lower().strip())
    if min_budget > 0:
        sql += " AND mp.budget_max >= ?"
        params.append(min_budget)
    if max_budget > 0:
        sql += " AND mp.budget_min <= ?"
        params.append(max_budget)
    sql += " ORDER BY mp.updated_at DESC"

    with _connect() as conn:
        rows = conn.execute(sql, params).fetchall()

    q_low = (q or "").lower().strip()
    s_low = (skill or "").lower().strip()
    out = []
    for r in rows:
        item = _project_row_to_dict(r, include_analysis=False)
        is_owner_or_hired = bool(
            viewer and (viewer.role == "admin" or r["client_id"] == viewer.id or r["hired_freelancer_id"] == viewer.id)
        )
        if not is_owner_or_hired:
            item["attachments"] = []
        if s_low and not any(s_low in sk for sk in item["skills"]):
            continue
        if q_low and q_low not in f"{item['title']} {item['description']} {' '.join(item['skills'])} {item['category']}".lower():
            continue
        out.append(item)
    return out


def update_marketplace_project_status(project_id: str, user: UserProfile, status: str) -> Dict[str, Any]:
    init_db()
    if status not in ("draft", "open", "in_progress", "completed", "cancelled"):
        raise MarketplaceError(400, "Invalid project status.")
    with _connect() as conn:
        row = conn.execute("SELECT * FROM marketplace_projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise MarketplaceError(404, "Project not found.")
        if user.role != "admin" and row["client_id"] != user.id:
            raise MarketplaceError(403, "Only the project owner or admin can update project status.")
        conn.execute(
            "UPDATE marketplace_projects SET status = ?, updated_at = ? WHERE id = ?",
            (status, _utc_now(), project_id),
        )
        if status == "completed" and row["hired_freelancer_id"]:
            conn.execute(
                "UPDATE freelancer_profiles SET completed_count = completed_count + 1 WHERE user_id = ?",
                (row["hired_freelancer_id"],),
            )
            _notify(conn, row["hired_freelancer_id"], "project", f"Project completed: {row['title']}", "Client marked the project completed. Please leave a review!", "freelancer", project_id)
        conn.commit()
    return get_marketplace_project(project_id, viewer=user)


def attach_file_to_project(project_id: str, user: UserProfile, file_meta: Dict[str, Any]) -> Dict[str, Any]:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM marketplace_projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise MarketplaceError(404, "Project not found.")
        if user.role != "admin" and row["client_id"] != user.id:
            raise MarketplaceError(403, "Only the project owner can attach documents.")
        atts = json.loads(row["attachments_json"] or "[]")
        atts.append(file_meta)
        conn.execute(
            "UPDATE marketplace_projects SET attachments_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(atts), _utc_now(), project_id),
        )
        conn.commit()
    return get_marketplace_project(project_id, viewer=user)


def submit_proposal(project_id: str, user: UserProfile, cover_letter: str, quote_amount: float, delivery_days: int, currency: str = "INR") -> Dict[str, Any]:
    init_db()
    if user.role not in ("freelancer", "user"):
        raise MarketplaceError(403, "Only Freelancer / User accounts can submit proposals.")
    clean_cover = (cover_letter or "").strip()
    if len(clean_cover) < 20:
        raise MarketplaceError(400, "Cover letter must be at least 20 characters.")
    if quote_amount <= 0:
        raise MarketplaceError(400, "Quote amount must be greater than zero.")

    now = _utc_now()
    with _connect() as conn:
        proj = conn.execute("SELECT * FROM marketplace_projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise MarketplaceError(404, "Project not found.")
        if proj["status"] != "open":
            raise MarketplaceError(400, "Proposals can only be submitted to open projects.")
        existing = conn.execute(
            "SELECT id FROM proposals WHERE project_id = ? AND freelancer_id = ?",
            (project_id, user.id),
        ).fetchone()
        if existing:
            raise MarketplaceError(409, "You have already submitted a proposal for this project.")

        pr_id = f"prp_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO proposals (
                id, project_id, freelancer_id, cover_letter, quote_amount, currency, delivery_days, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'submitted', ?, ?)
            """,
            (pr_id, project_id, user.id, clean_cover, float(quote_amount), currency.upper(), max(1, int(delivery_days)), now, now),
        )
        _notify(
            conn,
            proj["client_id"],
            "proposal",
            f"New proposal on {proj['title']}",
            f"{user.full_name} quoted {currency.upper()} {quote_amount:,.0f} ({delivery_days} days).",
            "client",
            project_id,
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT pr.*, u.full_name AS freelancer_name, mp.title AS project_title, mp.status AS project_status,
                   fp.headline, fp.skills_json, fp.rating_avg
            FROM proposals pr
            JOIN users u ON u.id = pr.freelancer_id
            JOIN marketplace_projects mp ON mp.id = pr.project_id
            LEFT JOIN freelancer_profiles fp ON fp.user_id = pr.freelancer_id
            WHERE pr.id = ?
            """,
            (pr_id,),
        ).fetchone()
        return _proposal_row_to_dict(row)


def list_project_proposals(project_id: str, viewer: UserProfile) -> List[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        proj = conn.execute("SELECT client_id FROM marketplace_projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise MarketplaceError(404, "Project not found.")
        if viewer.role not in ("admin",) and proj["client_id"] != viewer.id:
            # Freelancers only see their own proposal
            rows = conn.execute(
                """
                SELECT pr.*, u.full_name AS freelancer_name, mp.title AS project_title, mp.status AS project_status,
                       fp.headline, fp.skills_json, fp.rating_avg
                FROM proposals pr
                JOIN users u ON u.id = pr.freelancer_id
                JOIN marketplace_projects mp ON mp.id = pr.project_id
                LEFT JOIN freelancer_profiles fp ON fp.user_id = pr.freelancer_id
                WHERE pr.project_id = ? AND pr.freelancer_id = ?
                ORDER BY pr.created_at DESC
                """,
                (project_id, viewer.id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT pr.*, u.full_name AS freelancer_name, mp.title AS project_title, mp.status AS project_status,
                       fp.headline, fp.skills_json, fp.rating_avg
                FROM proposals pr
                JOIN users u ON u.id = pr.freelancer_id
                JOIN marketplace_projects mp ON mp.id = pr.project_id
                LEFT JOIN freelancer_profiles fp ON fp.user_id = pr.freelancer_id
                WHERE pr.project_id = ?
                ORDER BY CASE pr.status WHEN 'hired' THEN 0 WHEN 'shortlisted' THEN 1 WHEN 'submitted' THEN 2 ELSE 3 END, pr.quote_amount ASC
                """,
                (project_id,),
            ).fetchall()
    return [_proposal_row_to_dict(r) for r in rows]


def list_freelancer_proposals(freelancer_id: str) -> List[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT pr.*, u.full_name AS freelancer_name, mp.title AS project_title, mp.status AS project_status,
                   fp.headline, fp.skills_json, fp.rating_avg
            FROM proposals pr
            JOIN users u ON u.id = pr.freelancer_id
            JOIN marketplace_projects mp ON mp.id = pr.project_id
            LEFT JOIN freelancer_profiles fp ON fp.user_id = pr.freelancer_id
            WHERE pr.freelancer_id = ?
            ORDER BY pr.updated_at DESC
            """,
            (freelancer_id,),
        ).fetchall()
    return [_proposal_row_to_dict(r) for r in rows]


def update_proposal_status(proposal_id: str, user: UserProfile, action: str) -> Dict[str, Any]:
    """Client shortlists, rejects, or hires a proposal; freelancer can withdraw."""
    init_db()
    if action not in ("shortlisted", "rejected", "hired", "withdrawn"):
        raise MarketplaceError(400, "Invalid proposal action.")

    now = _utc_now()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT pr.*, mp.client_id, mp.title AS project_title
            FROM proposals pr
            JOIN marketplace_projects mp ON mp.id = pr.project_id
            WHERE pr.id = ?
            """,
            (proposal_id,),
        ).fetchone()
        if not row:
            raise MarketplaceError(404, "Proposal not found.")

        if action == "withdrawn":
            if row["freelancer_id"] != user.id:
                raise MarketplaceError(403, "Only the proposal author can withdraw it.")
        else:
            if user.role != "admin" and row["client_id"] != user.id:
                raise MarketplaceError(403, "Only the project client can shortlist, reject, or hire.")

        conn.execute("UPDATE proposals SET status = ?, updated_at = ? WHERE id = ?", (action, now, proposal_id))

        if action == "hired":
            # Reject other open proposals, mark project in_progress, and open real-time conversation!
            conn.execute(
                "UPDATE proposals SET status = 'rejected', updated_at = ? WHERE project_id = ? AND id != ? AND status IN ('submitted', 'shortlisted')",
                (now, row["project_id"], proposal_id),
            )
            conn.execute(
                """
                UPDATE marketplace_projects
                SET status = 'in_progress', hired_freelancer_id = ?, hired_proposal_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (row["freelancer_id"], proposal_id, now, row["project_id"]),
            )
            conv = conn.execute(
                "SELECT id FROM conversations WHERE project_id = ? AND client_id = ? AND freelancer_id = ?",
                (row["project_id"], row["client_id"], row["freelancer_id"]),
            ).fetchone()
            if not conv:
                cid = f"cnv_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    "INSERT INTO conversations (id, project_id, client_id, freelancer_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (cid, row["project_id"], row["client_id"], row["freelancer_id"], now, now),
                )
            _notify(
                conn,
                row["freelancer_id"],
                "hired",
                f"You were hired for {row['project_title']}!",
                f"Congratulations! Your proposal was accepted. Open Messages & Active Projects to begin.",
                "freelancer",
                row["project_id"],
            )
        elif action == "shortlisted":
            _notify(conn, row["freelancer_id"], "proposal", f"Shortlisted: {row['project_title']}", "The client shortlisted your proposal!", "freelancer", row["project_id"])
        conn.commit()
    return get_marketplace_project(row["project_id"], viewer=user)


def match_freelancers_for_project(project_id: str, viewer: Optional[UserProfile] = None) -> List[Dict[str, Any]]:
    """Explainable AI Matching engine scoring freelancers across 6 transparent dimensions."""
    proj = get_marketplace_project(project_id, viewer=viewer, require_participant=True)
    freelancers = list_freelancers()

    proj_skills = {s.lower() for s in (proj.get("skills") or [])}
    proj_cat = (proj.get("category") or "").lower()
    proj_text = f"{proj.get('title', '')} {proj.get('description', '')}".lower()
    budget_max = float(proj.get("budget_max") or 0)
    timeline_days = max(1, int(proj.get("timeline_days") or 14))
    est_hours = max(8.0, timeline_days * 2.5)

    ranked: List[Dict[str, Any]] = []
    for f in freelancers:
        reasons: List[str] = []
        f_skills = {s.lower() for s in (f.get("skills") or [])}

        # 1. Skill overlap (0–35 pts)
        overlap = sorted(proj_skills & f_skills)
        skill_score = int(round((len(overlap) / len(proj_skills)) * 35)) if proj_skills else 18
        if overlap:
            reasons.append(f"Matches {len(overlap)}/{max(1, len(proj_skills))} required skill(s): {', '.join(overlap[:5])}.")
        else:
            reasons.append("No exact required skill tag overlap yet.")

        # 2. Category match (0–15 pts)
        cat_match = f["category"].lower() == proj_cat or proj_cat in f["headline"].lower() or f["category"].lower() in proj_text
        cat_score = 15 if cat_match else 4
        if cat_match:
            reasons.append(f"Strong category alignment ({f['category']}).")

        # 3. Experience (0–15 pts)
        exp = int(f.get("experience_years") or 0)
        exp_score = min(15, exp * 3)
        reasons.append(f"{exp} year(s) of stated experience.")

        # 4. Portfolio relevance (0–15 pts)
        port_hits = 0
        for p_item in f.get("portfolio") or []:
            blob = f"{p_item.get('title', '')} {p_item.get('summary', '')}".lower()
            if any(sk in blob for sk in proj_skills) or any(w in blob for w in ("ecommerce", "booking", "delivery", "saas", "dashboard", "razorpay") if w in proj_text):
                port_hits += 1
        port_score = min(15, port_hits * 8 + (3 if f.get("portfolio") else 0))
        if port_hits:
            reasons.append(f"{port_hits} relevant portfolio project(s) matching this brief.")

        # 5. Budget compatibility (0–10 pts)
        rate = float(f.get("hourly_rate") or 0)
        est_cost = rate * est_hours
        if budget_max <= 0 or rate <= 0:
            budget_score = 7
        elif est_cost <= budget_max * 1.15:
            budget_score = 10
            reasons.append(f"Rate ({f['currency']} {rate:,.0f}/hr) fits project budget range.")
        else:
            budget_score = 4
            reasons.append(f"Rate ({f['currency']} {rate:,.0f}/hr) may exceed budget — discuss scope/MVP.")

        # 6. Availability (0–10 pts)
        avail = (f.get("availability") or "available").lower()
        avail_score = 10 if avail == "available" else (6 if avail == "limited" else 1)
        reasons.append(f"Current availability: {avail}.")

        total = min(100, skill_score + cat_score + exp_score + port_score + budget_score + avail_score)
        ranked.append(
            {
                "freelancer": f,
                "match_score": total,
                "matched_skills": overlap,
                "breakdown": {
                    "skills": skill_score,
                    "category": cat_score,
                    "experience": exp_score,
                    "portfolio": port_score,
                    "budget": budget_score,
                    "availability": avail_score,
                },
                "reasons": reasons,
            }
        )

    ranked.sort(key=lambda x: x["match_score"], reverse=True)
    return ranked
