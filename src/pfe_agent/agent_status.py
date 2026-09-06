from __future__ import annotations

from typing import Any

from .db import count_queued
from .runtime_flags import get_safe_mode_gmail
from .settings import Settings


async def build_agent_status(state: Any, settings: Settings) -> dict[str, Any]:
    queued = await count_queued(state.db)
    worker_running = bool(getattr(state, "worker_task", None)) and not state.worker_task.done()
    gt = getattr(state, "gmail_task", None)
    gmail_running = bool(gt) and not gt.done()
    ot = getattr(state, "outlook_task", None)
    outlook_running = bool(ot) and not ot.done()
    return {
        "agent": {
            "online": worker_running,
            "gmail_poller_online": gmail_running,
            "outlook_poller_online": outlook_running,
        },
        "queue": {"queued_jobs": queued},
        "config": {
            "send_confidence_threshold": settings.send_confidence_threshold,
            "gmail_send_mode": getattr(settings, "gmail_send_mode", "draft"),
            "outlook_send_mode": getattr(settings, "outlook_send_mode", "draft"),
            "safe_mode_gmail": bool(get_safe_mode_gmail()),
            "tool_calendar_enabled": bool(getattr(settings, "tool_calendar_enabled", True)),
            "tool_outlook_enabled": bool(getattr(settings, "tool_outlook_enabled", False)),
            "meeting_backend": getattr(settings, "meeting_backend", "google"),
            "document_intelligence_enabled": bool(getattr(settings, "document_intelligence_enabled", False)),
            "document_intelligence_model_id": getattr(settings, "document_intelligence_model_id", "prebuilt-layout"),
            "content_safety_enabled": bool(getattr(settings, "content_safety_enabled", False)),
            "anti_phishing_enabled": bool(getattr(settings, "anti_phishing_enabled", True)),
        },
    }
