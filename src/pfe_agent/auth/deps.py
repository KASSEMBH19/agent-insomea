from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import HTTPException, Request

from ..db import MongoDBHandle
from ..settings import Settings, get_settings
from .jwt_utils import ROLE_ADMIN, ROLE_EMPLOYEE, decode_access_token
from .users import find_user_by_id


@dataclass
class AuthUser:
    id: str
    email: str
    role: str
    display_name: str


def _bearer_token(request: Request) -> str | None:
    auth = request.headers.get("Authorization") or request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def _legacy_admin_key(request: Request, settings: Settings) -> bool:
    key = request.headers.get("X-Admin-Api-Key") or request.headers.get("x-admin-api-key")
    admin_key = (settings.admin_api_key or "").strip()
    return bool(admin_key and key and key == admin_key)


async def resolve_auth_user(request: Request, db: MongoDBHandle) -> AuthUser | None:
    settings = get_settings()
    token = _bearer_token(request)
    if not token:
        return None
    try:
        payload = decode_access_token(settings, token)
    except jwt.PyJWTError:
        return None
    user_id = str(payload.get("sub") or "")
    doc = await find_user_by_id(db, user_id)
    if not doc:
        return None
    return AuthUser(
        id=str(doc["_id"]),
        email=str(doc.get("email") or payload.get("email") or ""),
        role=str(doc.get("role") or payload.get("role") or ROLE_EMPLOYEE),
        display_name=str(doc.get("display_name") or payload.get("name") or ""),
    )


async def require_authenticated(request: Request, db: MongoDBHandle) -> AuthUser:
    user = await resolve_auth_user(request, db)
    if user:
        return user
    raise HTTPException(status_code=401, detail="Authentification requise")


async def require_admin(request: Request, db: MongoDBHandle) -> AuthUser:
    settings = get_settings()
    if _legacy_admin_key(request, settings):
        return AuthUser(id="legacy", email="admin@api-key", role=ROLE_ADMIN, display_name="API Key Admin")
    user = await resolve_auth_user(request, db)
    if user and user.role == ROLE_ADMIN:
        return user
    raise HTTPException(status_code=403, detail="Accès administrateur requis")


async def require_employee(request: Request, db: MongoDBHandle) -> AuthUser:
    user = await resolve_auth_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentification requise")
    if user.role == ROLE_EMPLOYEE:
        return user
    if user.role == ROLE_ADMIN:
        raise HTTPException(
            status_code=403,
            detail="Ce compte est administrateur. Utilisez l'espace /admin ou connectez-vous avec un compte employé.",
        )
    raise HTTPException(status_code=403, detail="Accès employé requis")


async def require_employee_or_admin(request: Request, db: MongoDBHandle) -> AuthUser:
    settings = get_settings()
    if _legacy_admin_key(request, settings):
        return AuthUser(id="legacy", email="admin@api-key", role=ROLE_ADMIN, display_name="API Key Admin")
    user = await resolve_auth_user(request, db)
    if user and user.role in (ROLE_ADMIN, ROLE_EMPLOYEE):
        return user
    raise HTTPException(status_code=401, detail="Authentification requise")
