from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth.deps import require_authenticated
from ..auth.jwt_utils import ROLE_EMPLOYEE, create_access_token
from ..auth.microsoft_login import build_microsoft_authorize_url, exchange_code_for_profile, new_oauth_state
from ..auth.passwords import verify_password
from ..auth.users import find_user_by_email, set_user_role, update_user_supervised_mailbox, upsert_microsoft_user, user_to_public
from ..settings import get_settings

log = logging.getLogger("pfe_agent.routers.auth")

# État OAuth court terme (MVP — une instance uvicorn)
_oauth_states: dict[str, float] = {}


class LoginBody(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=1)


class MicrosoftCallbackBody(BaseModel):
    code: str = Field(..., min_length=1)
    state: str | None = None


class RegisterBody(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=8)
    display_name: str | None = Field(None, max_length=120)


def _token_response(user_doc: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    token = create_access_token(
        settings=settings,
        user_id=str(user_doc["_id"]),
        email=str(user_doc.get("email") or ""),
        role=str(user_doc.get("role") or ROLE_EMPLOYEE),
        display_name=str(user_doc.get("display_name") or ""),
    )
    return {"access_token": token, "token_type": "bearer", "user": user_to_public(user_doc)}


def create_auth_router(*, get_db) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["auth"])

    @router.post("/login")
    async def login(body: LoginBody, request: Request):
        db = get_db(request)
        settings = get_settings()
        if not (getattr(settings, "jwt_secret", None) or "").strip():
            raise HTTPException(status_code=503, detail="JWT_SECRET non configuré")
        user = await find_user_by_email(db, body.email)
        if not user or not user.get("password_hash"):
            raise HTTPException(status_code=401, detail="Email ou mot de passe incorrect")
        if not verify_password(body.password, str(user["password_hash"])):
            raise HTTPException(status_code=401, detail="Email ou mot de passe incorrect")
        return _token_response(user)

    @router.post("/register")
    async def register(body: RegisterBody, request: Request):
        """Inscription désactivée — les employés utilisent Microsoft SSO (première connexion = création de compte)."""
        raise HTTPException(
            status_code=403,
            detail="Inscription par formulaire désactivée. Connectez-vous avec votre compte Microsoft.",
        )

    @router.get("/microsoft/url")
    async def microsoft_login_url():
        settings = get_settings()
        if not getattr(settings, "auth_microsoft_enabled", False):
            raise HTTPException(status_code=503, detail="SSO Microsoft désactivé")
        import time

        state = new_oauth_state()
        _oauth_states[state] = time.time() + 600
        url = build_microsoft_authorize_url(settings, state=state)
        return {"url": url, "state": state}

    @router.post("/microsoft/callback")
    async def microsoft_callback(body: MicrosoftCallbackBody, request: Request):
        settings = get_settings()
        db = get_db(request)
        if body.state and body.state not in _oauth_states:
            log.warning("OAuth state inconnu ou expiré")
        else:
            _oauth_states.pop(body.state or "", None)
        try:
            profile = await exchange_code_for_profile(settings, code=body.code)
        except Exception as e:
            log.exception("Microsoft SSO failed")
            raise HTTPException(status_code=401, detail=str(e)) from e

        # SSO Microsoft = espace employé uniquement (l'admin se connecte par email / mot de passe).
        user = await upsert_microsoft_user(
            db,
            email=profile["email"],
            display_name=profile["display_name"],
            microsoft_oid=profile["microsoft_oid"],
            default_role=ROLE_EMPLOYEE,
        )
        if user.get("role") != ROLE_EMPLOYEE:
            await set_user_role(db, str(user["_id"]), ROLE_EMPLOYEE)
            user["role"] = ROLE_EMPLOYEE
        if user.get("role") == ROLE_EMPLOYEE:
            agent_mb = (getattr(settings, "agent_mailbox_email", None) or "").strip().lower()
            if agent_mb and not user.get("supervised_mailbox"):
                updated = await update_user_supervised_mailbox(db, str(user["_id"]), agent_mb)
                if updated:
                    user = updated
        return _token_response(user)

    @router.get("/me")
    async def me(request: Request):
        db = get_db(request)
        user = await require_authenticated(request, db)
        if user.id == "legacy":
            return {"id": user.id, "email": user.email, "role": user.role, "display_name": user.display_name}
        doc = await find_user_by_email(db, user.email)
        if not doc:
            raise HTTPException(status_code=404, detail="Utilisateur introuvable")
        return user_to_public(doc)

    return router
