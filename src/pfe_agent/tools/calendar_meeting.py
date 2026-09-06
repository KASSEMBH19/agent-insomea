"""
Google Calendar : freebusy + création d'événement avec lien Meet (conferenceData).
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from ..settings import Settings
from .google_auth import get_google_credentials

log = logging.getLogger("pfe_agent.calendar")

_CAL_LOCK = threading.Lock()
_CAL_CACHE: dict[str, Any] = {}


def _calendar_api_disabled_message(err: HttpError) -> str | None:
    """403 accessNotConfigured : Calendar API non activée sur le projet GCP."""
    if err.resp.status != 403:
        return None
    try:
        raw = err.content.decode("utf-8", errors="replace") if err.content else ""
    except Exception:
        raw = str(err)
    if "accessNotConfigured" not in raw and "has not been used in project" not in raw:
        return None
    return (
        "L'API Google Calendar n'est pas activée pour le projet Google Cloud utilisé par credentials.json. "
        "Ouvre Google Cloud Console → APIs et services → Bibliothèque → « Google Calendar API » → Activer. "
        "Attends 1 à 2 minutes puis réessaie. "
        "Lien : https://console.cloud.google.com/apis/library/calendar-json.googleapis.com"
    )


def get_calendar_service(settings: Settings):
    creds = get_google_credentials(settings)
    ck = f"{settings.gmail_credentials_file}|{settings.gmail_token_file}|calendar_v3"
    with _CAL_LOCK:
        cached = _CAL_CACHE.get(ck)
        if cached is not None:
            return cached
    svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
    with _CAL_LOCK:
        _CAL_CACHE[ck] = svc
    return svc


def query_freebusy_sync(
    service,
    calendar_ids: list[str],
    time_min_iso: str,
    time_max_iso: str,
) -> dict[str, Any]:
    body = {
        "timeMin": time_min_iso,
        "timeMax": time_max_iso,
        "items": [{"id": cid} for cid in calendar_ids if cid],
    }
    return service.freebusy().query(body=body).execute()


def _merge_busy(fb: dict[str, Any]) -> list[tuple[datetime, datetime]]:
    busy_list: list[tuple[datetime, datetime]] = []
    for _cid, data in (fb.get("calendars") or {}).items():
        for b in data.get("busy") or []:
            s = datetime.fromisoformat(str(b["start"]).replace("Z", "+00:00"))
            e = datetime.fromisoformat(str(b["end"]).replace("Z", "+00:00"))
            busy_list.append((s, e))
    return busy_list


def _slot_free(busy: list[tuple[datetime, datetime]], start: datetime, end: datetime) -> bool:
    s_utc = start.astimezone(ZoneInfo("UTC"))
    e_utc = end.astimezone(ZoneInfo("UTC"))
    for bs, be in busy:
        if s_utc < be and e_utc > bs:
            return False
    return True


def pick_slot_after_conflicts(
    settings: Settings,
    calendar_id: str,
    tz_name: str,
    proposed_start: datetime,
    duration_minutes: int,
    step_minutes: int = 15,
    max_steps: int = 48,
) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    if proposed_start.tzinfo is None:
        proposed_start = proposed_start.replace(tzinfo=tz)

    service = get_calendar_service(settings)
    local = proposed_start.astimezone(tz)
    win_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if win_start > local:
        win_start -= timedelta(days=1)
    win_end = win_start + timedelta(days=3)

    try:
        fb = query_freebusy_sync(
            service,
            [calendar_id],
            win_start.isoformat(),
            win_end.isoformat(),
        )
    except HttpError as e:
        friendly = _calendar_api_disabled_message(e)
        if friendly:
            raise ValueError(friendly) from e
        log.warning("freebusy failed, using proposed slot without check: %s", e)
        dur = timedelta(minutes=duration_minutes)
        return proposed_start, proposed_start + dur
    except Exception as e:
        log.warning("freebusy failed, using proposed slot without check: %s", e)
        dur = timedelta(minutes=duration_minutes)
        return proposed_start, proposed_start + dur

    busy = _merge_busy(fb)
    dur = timedelta(minutes=duration_minutes)
    cand = proposed_start
    for _ in range(max_steps):
        ce = cand + dur
        if _slot_free(busy, cand, ce):
            return cand, ce
        cand = cand + timedelta(minutes=step_minutes)
    raise RuntimeError("Aucun créneau libre dans les 3 jours suivants (pas de 15 min).")


def insert_event_sync(
    settings: Settings,
    *,
    calendar_id: str,
    title: str,
    description: str,
    start: datetime,
    end: datetime,
    time_zone_iana: str,
    attendees: list[str],
    create_meet: bool,
    send_updates: str,
) -> dict[str, Any]:
    service = get_calendar_service(settings)
    tz = ZoneInfo(time_zone_iana)
    s_loc = start.astimezone(tz).replace(tzinfo=None).isoformat(timespec="seconds")
    e_loc = end.astimezone(tz).replace(tzinfo=None).isoformat(timespec="seconds")
    body: dict[str, Any] = {
        "summary": title,
        "description": description,
        "start": {"dateTime": s_loc, "timeZone": time_zone_iana},
        "end": {"dateTime": e_loc, "timeZone": time_zone_iana},
    }
    if attendees:
        body["attendees"] = [{"email": a.strip()} for a in attendees if a.strip()]
    if create_meet:
        body["conferenceData"] = {
            "createRequest": {
                "requestId": uuid.uuid4().hex[:16],
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        }
    try:
        return (
            service.events()
            .insert(
                calendarId=calendar_id,
                body=body,
                conferenceDataVersion=1 if create_meet else 0,
                sendUpdates=send_updates,
            )
            .execute()
        )
    except HttpError as e:
        friendly = _calendar_api_disabled_message(e)
        if friendly:
            raise ValueError(friendly) from e
        raise
