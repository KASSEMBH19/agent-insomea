"""
Orchestration : LLM (titre, description, créneau) → freebusy → Calendar + Meet.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .llm import generate_json_only
from .settings import Settings
from .tools.calendar_meeting import insert_event_sync, pick_slot_after_conflicts

log = logging.getLogger("pfe_agent.meeting")

MEETING_PROMPT = """Tu prépares une réunion professionnelle en français.
À partir du JSON utilisateur (objectif, durée en minutes, fuseau IANA, créneau préféré optionnel), réponds avec un unique objet JSON :
{
  "title": "titre court (max 90 caractères)",
  "description": "2 à 5 phrases + éventuellement des puces Markdown pour l'ordre du jour",
  "start_local": "YYYY-MM-DDTHH:MM:SS",
  "end_local": "YYYY-MM-DDTHH:MM:SS"
}
Règles :
- start_local / end_local : heure LOCALE du fuseau indiqué, sans suffixe Z ni offset.
- La durée entre start_local et end_local doit correspondre à duration_minutes (à quelques minutes près).
- Si preferred_start est fourni, base-toi dessus.
- Sinon si preferred_date (YYYY-MM-DD) est fourni, propose entre 09:00 et 17:00 ce jour-là.
- Sinon propose le prochain jour ouvrable à 10:00 (lundi–vendredi).
- Sois concret et aligné sur objective."""


def _normalize_emails(attendees: list[str]) -> list[str]:
    out: list[str] = []
    for a in attendees:
        a = (a or "").strip().lower()
        if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", a):
            out.append(a)
    return sorted(set(out))


def _parse_local_dt(s: str, tz_name: str) -> datetime:
    s = (s or "").strip()
    if not s:
        raise ValueError("empty datetime")
    if s.endswith("Z"):
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    try:
        parsed = datetime.fromisoformat(s)
    except ValueError:
        parsed = None
    else:
        if parsed.tzinfo is not None:
            return parsed
        return parsed.replace(tzinfo=ZoneInfo(tz_name))
    base = s[:19] if len(s) >= 19 else s
    naive = datetime.fromisoformat(base)
    return naive.replace(tzinfo=ZoneInfo(tz_name))


async def create_meeting_orchestrated(settings: Settings, body: dict[str, Any]) -> dict[str, Any]:
    backend = (getattr(settings, "meeting_backend", "google") or "google").strip().lower()
    if backend == "microsoft":
        return await _create_meeting_microsoft(settings, body)
    return await _create_meeting_google(settings, body)


async def _create_meeting_google(settings: Settings, body: dict[str, Any]) -> dict[str, Any]:
    if not settings.tool_calendar_enabled:
        raise ValueError("TOOL_CALENDAR_ENABLED=false")

    objective = str(body.get("objective") or "").strip()
    if len(objective) < 5:
        raise ValueError("objectif trop court")

    duration_minutes = int(body.get("duration_minutes") or 60)
    attendees = _normalize_emails(list(body.get("attendees") or []))
    tz_name = str(body.get("timezone") or "Europe/Paris").strip() or "Europe/Paris"
    preferred_start = body.get("preferred_start")
    preferred_date = body.get("preferred_date")
    create_meet = bool(body.get("create_google_meet", True))

    user_payload: dict[str, Any] = {
        "objective": objective,
        "duration_minutes": duration_minutes,
        "timezone": tz_name,
        "preferred_start": preferred_start,
        "preferred_date": preferred_date,
        "attendees": attendees,
    }

    raw_json, meta = await asyncio.to_thread(
        lambda: generate_json_only(
            settings=settings,
            system_prompt=MEETING_PROMPT,
            user_payload=user_payload,
            max_tokens=900,
        )
    )

    try:
        plan = json.loads(raw_json)
    except json.JSONDecodeError as e:
        log.warning("LLM meeting JSON invalid: %s", raw_json[:500])
        raise ValueError(f"Réponse LLM invalide: {e}") from e

    title = str(plan.get("title") or "Réunion").strip()[:200]
    description = str(plan.get("description") or "").strip()
    start_s = str(plan.get("start_local") or "").strip()
    end_s = str(plan.get("end_local") or "").strip()
    if not start_s or not end_s:
        raise ValueError("Plan LLM incomplet (start_local/end_local)")

    start_local = _parse_local_dt(start_s, tz_name)
    end_local = _parse_local_dt(end_s, tz_name)
    expected_end = start_local + timedelta(minutes=duration_minutes)
    if abs((end_local - start_local).total_seconds() - duration_minutes * 60) > 180:
        end_local = expected_end

    cal_id = getattr(settings, "google_calendar_id", "primary") or "primary"
    final_start, final_end = await asyncio.to_thread(
        pick_slot_after_conflicts,
        settings,
        cal_id,
        tz_name,
        start_local,
        duration_minutes,
    )

    send_updates = str(getattr(settings, "meeting_send_updates", "all") or "all")
    if send_updates not in ("all", "none", "externalOnly"):
        send_updates = "all"

    event = await asyncio.to_thread(
        insert_event_sync,
        settings,
        calendar_id=cal_id,
        title=title,
        description=description,
        start=final_start,
        end=final_end,
        time_zone_iana=tz_name,
        attendees=attendees,
        create_meet=create_meet,
        send_updates=send_updates,
    )

    meet_link: str | None = event.get("hangoutLink")
    if not meet_link:
        conf = event.get("conferenceData") or {}
        for ep in conf.get("entryPoints") or []:
            if ep.get("entryPointType") == "video":
                meet_link = ep.get("uri")
                break

    return {
        "ok": True,
        "backend": "google",
        "event_id": event.get("id"),
        "html_link": event.get("htmlLink"),
        "hangout_link": meet_link,
        "start": (event.get("start") or {}).get("dateTime"),
        "end": (event.get("end") or {}).get("dateTime"),
        "title": title,
        "calendar_id": cal_id,
        "llm": {
            "provider": meta.get("provider"),
            "total_tokens": meta.get("total_tokens"),
            "duration_ms": meta.get("duration_ms"),
        },
    }


async def _create_meeting_microsoft(settings: Settings, body: dict[str, Any]) -> dict[str, Any]:
    """Même flux LLM, puis Graph calendar + Teams."""
    from .tools.graph_calendar import graph_create_meeting_event, graph_pick_slot_after_conflicts

    if not (getattr(settings, "graph_client_id", None) or "").strip():
        raise ValueError("MEETING_BACKEND=microsoft requiert GRAPH_CLIENT_ID")

    objective = str(body.get("objective") or "").strip()
    if len(objective) < 5:
        raise ValueError("objectif trop court")

    duration_minutes = int(body.get("duration_minutes") or 60)
    attendees = _normalize_emails(list(body.get("attendees") or []))
    tz_name = str(body.get("timezone") or "Europe/Paris").strip() or "Europe/Paris"
    preferred_start = body.get("preferred_start")
    preferred_date = body.get("preferred_date")
    create_teams = bool(body.get("create_google_meet", True))

    user_payload: dict[str, Any] = {
        "objective": objective,
        "duration_minutes": duration_minutes,
        "timezone": tz_name,
        "preferred_start": preferred_start,
        "preferred_date": preferred_date,
        "attendees": attendees,
    }

    raw_json, meta = await asyncio.to_thread(
        lambda: generate_json_only(
            settings=settings,
            system_prompt=MEETING_PROMPT,
            user_payload=user_payload,
            max_tokens=900,
        )
    )

    try:
        plan = json.loads(raw_json)
    except json.JSONDecodeError as e:
        log.warning("LLM meeting JSON invalid: %s", raw_json[:500])
        raise ValueError(f"Réponse LLM invalide: {e}") from e

    title = str(plan.get("title") or "Réunion").strip()[:200]
    description = str(plan.get("description") or "").strip()
    start_s = str(plan.get("start_local") or "").strip()
    end_s = str(plan.get("end_local") or "").strip()
    if not start_s or not end_s:
        raise ValueError("Plan LLM incomplet (start_local/end_local)")

    start_local = _parse_local_dt(start_s, tz_name)
    end_local = _parse_local_dt(end_s, tz_name)
    expected_end = start_local + timedelta(minutes=duration_minutes)
    if abs((end_local - start_local).total_seconds() - duration_minutes * 60) > 180:
        end_local = expected_end

    final_start, final_end = await asyncio.to_thread(
        graph_pick_slot_after_conflicts,
        settings,
        tz_name=tz_name,
        proposed_start=start_local,
        duration_minutes=duration_minutes,
    )

    event = await asyncio.to_thread(
        graph_create_meeting_event,
        settings,
        title=title,
        description=description,
        start=final_start,
        end=final_end,
        time_zone_iana=tz_name,
        attendees=attendees,
        create_teams=create_teams,
    )

    oln = event.get("onlineMeeting") or {}
    join_url = oln.get("joinUrl") if isinstance(oln, dict) else None

    return {
        "ok": True,
        "backend": "microsoft",
        "event_id": event.get("id"),
        "html_link": event.get("webLink"),
        "hangout_link": join_url,
        "start": (event.get("start") or {}).get("dateTime"),
        "end": (event.get("end") or {}).get("dateTime"),
        "title": title,
        "calendar_id": "me",
        "llm": {
            "provider": meta.get("provider"),
            "total_tokens": meta.get("total_tokens"),
            "duration_ms": meta.get("duration_ms"),
        },
    }
