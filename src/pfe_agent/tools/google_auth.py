"""
OAuth Google partagé (Gmail + Calendar).
Les scopes sont fusionnés : un seul token.json après consentement.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from ..settings import Settings

log = logging.getLogger("pfe_agent.google_auth")

_GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar.events",
]

_LOCK = threading.Lock()
_CREDENTIALS_CACHE: dict[str, Credentials] = {}


def google_oauth_scopes() -> list[str]:
    return list(_GOOGLE_SCOPES)


def get_google_credentials(settings: Settings) -> Credentials:
    """
    Charge ou rafraîchit les credentials OAuth avec scopes Gmail + Calendar.
    """
    from google.auth.exceptions import RefreshError

    if not settings.gmail_credentials_file or not os.path.exists(settings.gmail_credentials_file):
        raise RuntimeError(
            "Missing Google OAuth credentials.json. "
            "Place credentials.json à la racine (ou définis GMAIL_CREDENTIALS_FILE)."
        )
    if not settings.gmail_token_file:
        raise RuntimeError("Missing GMAIL_TOKEN_FILE")

    cache_key = f"{settings.gmail_credentials_file}|{settings.gmail_token_file}"
    with _LOCK:
        cached = _CREDENTIALS_CACHE.get(cache_key)
    if cached is not None:
        if cached.valid:
            return cached
        if cached.expired and cached.refresh_token:
            try:
                cached.refresh(Request())
                with open(settings.gmail_token_file, "w", encoding="utf-8") as f:
                    f.write(cached.to_json())
                return cached
            except RefreshError:
                with _LOCK:
                    _CREDENTIALS_CACHE.pop(cache_key, None)
                try:
                    if os.path.exists(settings.gmail_token_file):
                        os.remove(settings.gmail_token_file)
                except Exception:
                    raise

    scopes = google_oauth_scopes()
    creds: Credentials | None = None
    if os.path.exists(settings.gmail_token_file):
        try:
            creds = Credentials.from_authorized_user_file(settings.gmail_token_file, scopes)
        except json.JSONDecodeError:
            try:
                os.remove(settings.gmail_token_file)
            except Exception:
                raise
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError:
                try:
                    if os.path.exists(settings.gmail_token_file):
                        os.remove(settings.gmail_token_file)
                except Exception:
                    raise
                creds = None
        if not creds or not creds.valid:
            flow = InstalledAppFlow.from_client_secrets_file(settings.gmail_credentials_file, scopes)
            mode = (getattr(settings, "gmail_oauth_mode", "local_server") or "local_server").lower()
            if mode == "console":
                auth_url, _ = flow.authorization_url(
                    access_type="offline",
                    include_granted_scopes="true",
                    prompt="consent",
                )
                print("\n=== Google OAuth (Gmail + Calendar) — mode console ===")
                print("1) Ouvre cette URL, autorise l'accès Gmail et Google Calendar.")
                print(auth_url)
                code = input("\n2) Colle le code de validation: ").strip()
                flow.fetch_token(code=code)
                creds = flow.credentials
            else:
                creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")

        with open(settings.gmail_token_file, "w", encoding="utf-8") as f:
            f.write(creds.to_json())

    with _LOCK:
        _CREDENTIALS_CACHE[cache_key] = creds
    return creds


def invalidate_google_credentials_cache() -> None:
    with _LOCK:
        _CREDENTIALS_CACHE.clear()
