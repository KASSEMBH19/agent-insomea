"""
Microsoft Graph — calendrier : disponibilités (calendarView) + événement avec Teams.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ..settings import Settings
from .graph_auth import get_graph_access_token

log = logging.getLogger("pfe_agent.graph_calendar")

GRAPH = "https://graph.microsoft.com/v1.0"


def _headers(settings: Settings) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {get_graph_access_token(settings)}",
        "Content-Type": "application/json",
    }


def _get_json(settings: Settings, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
    with httpx.Client(timeout=90.0) as client:
        r = client.get(f"{GRAPH}{path}", headers=_headers(settings), params=params)
        r.raise_for_status()
        return r.json()


def _post_json(settings: Settings, path: str, body: dict[str, Any]) -> dict[str, Any]:
    with httpx.Client(timeout=90.0) as client:
        r = client.post(f"{GRAPH}{path}", headers=_headers(settings), json=body)
        r.raise_for_status()
        return r.json() if r.text.strip() else {}


def _merge_busy_from_calendar_view(events: list[dict[str, Any]]) -> list[tuple[datetime, datetime]]:
    busy: list[tuple[datetime, datetime]] = []
    for ev in events:
        s = ev.get("start") or {}
        e = ev.get("end") or {}
        sd = s.get("dateTime")
        ed = e.get("dateTime")
        if not sd or not ed:
            continue
        # Graph renvoie souvent un offset ou Z
        sdt = datetime.fromisoformat(str(sd).replace("Z", "+00:00"))
        edt = datetime.fromisoformat(str(ed).replace("Z", "+00:00"))
        busy.append((sdt, edt))
    return busy


def _slot_free(busy: list[tuple[datetime, datetime]], start: datetime, end: datetime) -> bool:
    s_utc = start.astimezone(ZoneInfo("UTC"))
    e_utc = end.astimezone(ZoneInfo("UTC"))
    for bs, be in busy:
        if s_utc < be and e_utc > bs:
            return False
    return True


def graph_pick_slot_after_conflicts(
    settings: Settings,
    *,
    tz_name: str,
    proposed_start: datetime,
    duration_minutes: int,
    step_minutes: int = 15,
    max_steps: int = 48,
) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    if proposed_start.tzinfo is None:
        proposed_start = proposed_start.replace(tzinfo=tz)

    local = proposed_start.astimezone(tz)
    win_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if win_start > local:
        win_start -= timedelta(days=1)
    win_end = win_start + timedelta(days=3)

    # ISO sans offset pour paramètres calendarView (Graph accepte avec timezone dans l'événement)
    fmt = "%Y-%m-%dT%H:%M:%S.0000000"
    start_s = win_start.astimezone(ZoneInfo("UTC")).strftime(fmt) + "Z"
    end_s = win_end.astimezone(ZoneInfo("UTC")).strftime(fmt) + "Z"

    try:
        data = _get_json(
            settings,
            "/me/calendarView",
            params={
                "startDateTime": start_s,
                "endDateTime": end_s,
                "$select": "start,end,showAs",
                "$top": 200,
            },
        )
        events = [e for e in (data.get("value") or []) if str(e.get("showAs") or "").lower() not in ("free", "workingelsewhere")]
        busy = _merge_busy_from_calendar_view(events)
    except Exception as e:
        log.warning("calendarView failed, slot sans vérif: %s", e)
        dur = timedelta(minutes=duration_minutes)
        return proposed_start, proposed_start + dur

    dur = timedelta(minutes=duration_minutes)
    cand = proposed_start
    for _ in range(max_steps):
        ce = cand + dur
        if _slot_free(busy, cand, ce):
            return cand, ce
        cand = cand + timedelta(minutes=step_minutes)
    raise RuntimeError("Aucun créneau libre dans les 3 jours suivants (pas de 15 min).")


def graph_create_meeting_event(
    settings: Settings,
    *,
    title: str,
    description: str,
    start: datetime,
    end: datetime,
    time_zone_iana: str,
    attendees: list[str],
    create_teams: bool,
) -> dict[str, Any]:
    tz = ZoneInfo(time_zone_iana)
    s_loc = start.astimezone(tz).replace(tzinfo=None).isoformat(timespec="seconds")
    e_loc = end.astimezone(tz).replace(tzinfo=None).isoformat(timespec="seconds")

    body: dict[str, Any] = {
        "subject": title,
        "body": {"contentType": "text", "content": description},
        "start": {"dateTime": s_loc, "timeZone": time_zone_iana},
        "end": {"dateTime": e_loc, "timeZone": time_zone_iana},
    }
    if attendees:
        body["attendees"] = [{"emailAddress": {"address": a.strip()}, "type": "required"} for a in attendees if a.strip()]
    if create_teams:
        body["isOnlineMeeting"] = True
        body["onlineMeetingProvider"] = "teamsForBusiness"

    return _post_json(settings, "/me/events", body)
