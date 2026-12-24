#!/usr/bin/env python3
"""Create (or promote) a BriefReady administrator account with a password you choose.

Usage:
    python scripts/create_admin.py --email admin@yourdomain.com --name "Site Admin"
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.env_loader import load_project_env

load_project_env()

from services.auth import AuthError, create_admin_account


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a BriefReady admin account securely.")
    parser.add_argument("--email", required=True, help="Admin email address")
    parser.add_argument("--name", default="Platform Admin", help="Admin display name")
    args = parser.parse_args()

    password = getpass.getpass("Choose admin password (min 10 chars): ")
    confirm = getpass.getpass("Confirm admin password: ")
    if password != confirm:
        print("Error: Passwords do not match.", file=sys.stderr)
        return 1
    if len(password) < 10:
        print("Error: Admin password must be at least 10 characters long.", file=sys.stderr)
        return 1

    try:
        profile = create_admin_account(args.name, args.email, password)
        print(f"Created admin account: {profile.email} (id={profile.id})")
        return 0
    except AuthError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
