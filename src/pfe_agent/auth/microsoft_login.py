from __future__ import annotations

import logging
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx

log = logging.getLogger("pfe_agent.auth.microsoft")

GRAPH_ME = "https://graph.microsoft.com/v1.0/me"
SCOPES = ["openid", "profile", "email", "User.Read", "offline_access"]


def _authority(tenant_id: str) -> str:
    tid = (tenant_id or "common").strip()
    return f"https://login.microsoftonline.com/{tid}"


def build_microsoft_authorize_url(settings: Any, *, state: str) -> str:
    client_id = (getattr(settings, "auth_microsoft_client_id", None) or getattr(settings, "graph_client_id", None) or "").strip()
    if not client_id:
        raise RuntimeError("AUTH_MICROSOFT_CLIENT_ID ou GRAPH_CLIENT_ID requis pour SSO")
    redirect_uri = (getattr(settings, "auth_microsoft_redirect_uri", None) or "").strip()
    if not redirect_uri:
        raise RuntimeError("AUTH_MICROSOFT_REDIRECT_URI manquant")
    tenant = (getattr(settings, "auth_microsoft_tenant_id", None) or getattr(settings, "graph_tenant_id", "common") or "common").strip()
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "response_mode": "query",
        "scope": " ".join(SCOPES),
        "state": state,
        "prompt": "select_account",
    }
    return f"{_authority(tenant)}/oauth2/v2.0/authorize?{urlencode(params)}"


def _parse_microsoft_token_error(response: httpx.Response) -> str:
    try:
        data = response.json()
        desc = str(data.get("error_description") or data.get("error") or "").strip()
        if desc:
            return desc
    except Exception:
        pass
    text = (response.text or "").strip()
    return text[:400] if text else f"HTTP {response.status_code}"


async def exchange_code_for_profile(settings: Any, *, code: str) -> dict[str, str]:
    client_id = (getattr(settings, "auth_microsoft_client_id", None) or getattr(settings, "graph_client_id", None) or "").strip()
    client_secret = (getattr(settings, "auth_microsoft_client_secret", None) or "").strip()
    redirect_uri = (getattr(settings, "auth_microsoft_redirect_uri", None) or "").strip()
    tenant = (getattr(settings, "auth_microsoft_tenant_id", None) or getattr(settings, "graph_tenant_id", "common") or "common").strip()

    if not client_id or not redirect_uri:
        raise RuntimeError("Configuration Microsoft SSO incomplète")

    token_url = f"{_authority(tenant)}/oauth2/v2.0/token"
    data: dict[str, str] = {
        "client_id": client_id,
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "scope": " ".join(SCOPES),
    }
    if client_secret:
        data["client_secret"] = client_secret
    elif not client_secret:
        log.warning(
            "AUTH_MICROSOFT_CLIENT_SECRET absent — requis pour une app Web avec échange serveur"
        )

    async with httpx.AsyncClient(timeout=60.0) as client:
        tr = await client.post(token_url, data=data)
        if tr.status_code >= 400:
            detail = _parse_microsoft_token_error(tr)
            log.warning("Microsoft token error (%s): %s", tr.status_code, detail)
            hint = ""
            if "invalid_client" in detail.lower() or "7000215" in detail:
                hint = (
                    " Vérifiez AUTH_MICROSOFT_CLIENT_SECRET : copiez la colonne « Valeur » "
                    "(pas l'ID du secret) dans Azure > Certificats et secrets."
                )
            raise RuntimeError(f"Échec échange code Microsoft : {detail}.{hint}")
        token_json = tr.json()
        access_token = str(token_json.get("access_token") or "")
        if not access_token:
            raise RuntimeError("access_token Microsoft manquant")

        pr = await client.get(
            GRAPH_ME,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"$select": "id,mail,userPrincipalName,displayName"},
        )
        pr.raise_for_status()
        profile = pr.json()

    email = (
        str(profile.get("mail") or profile.get("userPrincipalName") or "").strip().lower()
    )
    if not email:
        raise RuntimeError("Email introuvable dans le profil Microsoft")
    return {
        "email": email,
        "display_name": str(profile.get("displayName") or email),
        "microsoft_oid": str(profile.get("id") or ""),
    }


def new_oauth_state() -> str:
    return secrets.token_urlsafe(32)
