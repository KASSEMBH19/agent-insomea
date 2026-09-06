from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from ..settings import Settings

ROLE_ADMIN = "admin"
ROLE_EMPLOYEE = "employee"
VALID_ROLES = {ROLE_ADMIN, ROLE_EMPLOYEE}


def create_access_token(*, settings: Settings, user_id: str, email: str, role: str, display_name: str) -> str:
    secret = (getattr(settings, "jwt_secret", None) or "").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET manquant")
    role_norm = (role or ROLE_EMPLOYEE).strip().lower()
    if role_norm not in VALID_ROLES:
        role_norm = ROLE_EMPLOYEE
    minutes = int(getattr(settings, "jwt_expire_minutes", 480) or 480)
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": user_id,
        "email": email.strip().lower(),
        "role": role_norm,
        "name": display_name or email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=minutes)).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    secret = (getattr(settings, "jwt_secret", None) or "").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET manquant")
    return jwt.decode(token, secret, algorithms=["HS256"])
