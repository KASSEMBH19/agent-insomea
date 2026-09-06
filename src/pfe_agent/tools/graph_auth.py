"""
Authentification Microsoft Graph (MSAL) — déléguée (utilisateur).
Cache de token dans un fichier JSON (comme token.json côté Google).
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

log = logging.getLogger("pfe_agent.graph_auth")

# Scopes délégués : messagerie + calendrier + réunion Teams via événement en ligne
GRAPH_SCOPES: list[str] = [
    "https://graph.microsoft.com/User.Read",
    "https://graph.microsoft.com/Mail.ReadWrite",
    "https://graph.microsoft.com/Mail.Send",
    "https://graph.microsoft.com/Calendars.ReadWrite",
]


def _authority(tenant_id: str) -> str:
    tid = (tenant_id or "common").strip()
    return f"https://login.microsoftonline.com/{tid}"


def get_graph_access_token(settings: Any) -> str:
    import msal

    client_id = (getattr(settings, "graph_client_id", None) or "").strip()
    if not client_id:
        raise RuntimeError("GRAPH_CLIENT_ID manquant dans la configuration.")

    tenant = (getattr(settings, "graph_tenant_id", None) or "common").strip() or "common"
    cache_path = getattr(settings, "graph_token_cache_path", None) or "graph_token.json"
    mode = (getattr(settings, "graph_oauth_mode", "interactive") or "interactive").strip().lower()

    cache = msal.SerializableTokenCache()
    if os.path.exists(cache_path):
        try:
            cache.deserialize(open(cache_path, encoding="utf-8").read())
        except Exception:
            log.warning("Cache Graph illisible, nouveau consentement requis.")

    app = msal.PublicClientApplication(
        client_id,
        authority=_authority(tenant),
        token_cache=cache,
    )

    accounts = app.get_accounts()
    result: dict[str, Any] | None = None
    if accounts:
        result = app.acquire_token_silent(GRAPH_SCOPES, account=accounts[0])

    if not result:
        if mode == "device":
            flow = app.initiate_device_flow(scopes=GRAPH_SCOPES)
            if "user_code" not in flow:
                raise RuntimeError(flow.get("error_description") or "device flow failed")
            print("\n=== Microsoft Graph (device code) ===")
            print(flow.get("message", ""))
            result = app.acquire_token_by_device_flow(flow)
        else:
            result = app.acquire_token_interactive(scopes=GRAPH_SCOPES)

    if cache.has_state_changed:
        with open(cache_path, "w", encoding="utf-8") as f:
            f.write(cache.serialize())

    if not result or "access_token" not in result:
        err = (result or {}).get("error_description") or (result or {}).get("error") or "token manquant"
        raise RuntimeError(f"Microsoft Graph OAuth: {err}")

    return str(result["access_token"])
