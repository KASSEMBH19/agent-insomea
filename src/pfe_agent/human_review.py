"""
Intervention humaine sur les jobs email (approve / reject / edit & send / regenerate).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .db import MongoDBHandle, add_audit_v2, update_job_result
from .email_branding import prepare_outbound_reply
from .llm import generate_reply
from .settings import Settings
from .tools.gmail import gmail_create_and_send_reply, gmail_get_message_view, gmail_mark_processed
from .tools.outlook_mail import outlook_create_and_send_reply, outlook_mark_processed

log = logging.getLogger("pfe_agent.human_review")

HUMAN_ACTIONABLE_STATUSES = ("needs_review", "done_draft_only")

REJECT_REASON_CODES = (
    "tone",
    "factual",
    "off_topic",
    "legal",
    "incomplete",
    "other",
)


def _mail_from_job(job: dict[str, Any]) -> dict[str, Any]:
    payload = job.get("payload") or {}
    g = payload.get("gmail") if isinstance(payload.get("gmail"), dict) else {}
    if g.get("from_email") or g.get("subject"):
        return g
    o = payload.get("outlook") if isinstance(payload.get("outlook"), dict) else {}
    return o


def _default_reply_text(job: dict[str, Any]) -> str:
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    llm = result.get("llm_reply") if isinstance(result.get("llm_reply"), dict) else {}
    return str(llm.get("reply_text") or "").strip()


def _message_text_from_job(job: dict[str, Any]) -> str:
    payload = job.get("payload") or {}
    return str(payload.get("text") or payload.get("body") or "").strip()


async def _send_gmail_reply(settings: Settings, job: dict[str, Any], reply_text: str) -> str:
    payload = job.get("payload") or {}
    mail = _mail_from_job(job)
    message_id = str(mail.get("message_id") or payload.get("message_id") or "")
    if not message_id:
        raise ValueError("message_id Gmail manquant")

    if not mail.get("thread_id"):
        view = await asyncio.to_thread(gmail_get_message_view, settings, message_id=message_id)
        mail = {
            "message_id": view.message_id,
            "thread_id": view.thread_id,
            "from_email": view.from_email,
            "subject": view.subject,
            "original_message_id": view.original_message_id,
        }

    outbound = prepare_outbound_reply(settings, reply_text)
    draft_id = await asyncio.to_thread(
        gmail_create_and_send_reply,
        settings,
        thread_id=str(mail.get("thread_id") or ""),
        to_email=str(mail.get("from_email") or ""),
        subject=str(mail.get("subject") or ""),
        original_message_id=mail.get("original_message_id"),
        reply_body_text=outbound.plain,
        reply_body_html=outbound.html,
        send=True,
    )
    await asyncio.to_thread(gmail_mark_processed, settings, message_id=message_id)
    return draft_id


async def _send_outlook_reply(settings: Settings, job: dict[str, Any], reply_text: str) -> str:
    payload = job.get("payload") or {}
    mail = _mail_from_job(job)
    message_id = str(mail.get("message_id") or payload.get("message_id") or "")
    if not message_id:
        raise ValueError("message_id Outlook manquant")

    outbound = prepare_outbound_reply(settings, reply_text)
    draft_id = await asyncio.to_thread(
        outlook_create_and_send_reply,
        settings,
        message_id=message_id,
        reply_body_text=outbound.plain,
        reply_body_html=outbound.html,
        send=True,
    )
    await asyncio.to_thread(outlook_mark_processed, settings, message_id=message_id)
    return draft_id


async def send_human_reply(
    settings: Settings,
    db: MongoDBHandle,
    *,
    job: dict[str, Any],
    reply_text: str,
    user_email: str,
    action: str,
    note: str | None = None,
) -> dict[str, Any]:
    text = (reply_text or "").strip()
    if not text:
        raise ValueError("Texte de réponse requis")

    job_id = str(job.get("_id") or "")
    job_type = str(job.get("job_type") or "")
    status = str(job.get("status") or "")
    if status not in HUMAN_ACTIONABLE_STATUSES:
        raise ValueError(f"Action impossible pour le statut « {status} »")

    if job_type == "gmail_incoming":
        if not settings.tool_gmail_enabled:
            raise ValueError("Gmail désactivé")
        draft_id = await _send_gmail_reply(settings, job, text)
        provider = "gmail"
    elif job_type == "outlook_incoming":
        if not settings.tool_outlook_enabled:
            raise ValueError("Outlook désactivé")
        draft_id = await _send_outlook_reply(settings, job, text)
        provider = "outlook"
    else:
        raise ValueError("Type de job non pris en charge")

    result = {
        "action": action,
        "human_reviewer": user_email,
        "provider": provider,
        "draft_id": draft_id,
        "reply_text": text[:8000],
        "note": (note or "").strip() or None,
        "previous_status": status,
    }
    prev = job.get("result") if isinstance(job.get("result"), dict) else {}
    if prev.get("llm_reply"):
        result["llm_reply"] = prev["llm_reply"]
    if prev.get("importance_score") is not None:
        result["importance_score"] = prev.get("importance_score")
    if prev.get("reason"):
        result["reason"] = prev.get("reason")

    await update_job_result(db, job_id=job_id, status="done_human_sent", result=result, last_error=None)
    await add_audit_v2(
        db,
        job_id=job_id,
        event_type="human_review_sent",
        data={"action": action, "by": user_email, "note": note},
        actor={"provider": "employee", "conversation_key": user_email},
        trace_id=None,
    )
    return result


async def reject_human_review(
    settings: Settings,
    db: MongoDBHandle,
    *,
    job: dict[str, Any],
    user_email: str,
    note: str | None = None,
    reason_code: str | None = None,
) -> dict[str, Any]:
    job_id = str(job.get("_id") or "")
    status = str(job.get("status") or "")
    if status not in HUMAN_ACTIONABLE_STATUSES:
        raise ValueError(f"Rejet impossible pour le statut « {status} »")

    code = (reason_code or "").strip().lower() or None
    if code and code not in REJECT_REASON_CODES:
        raise ValueError(f"Motif de rejet invalide: {code}")

    result = {
        "action": "human_rejected",
        "human_reviewer": user_email,
        "note": (note or "").strip() or None,
        "reason_code": code,
        "previous_status": status,
    }
    prev = job.get("result") if isinstance(job.get("result"), dict) else {}
    if prev:
        result["previous_result"] = {k: prev[k] for k in ("reason", "importance_score", "llm_reply") if k in prev}

    await update_job_result(db, job_id=job_id, status="human_rejected", result=result, last_error=None)
    await add_audit_v2(
        db,
        job_id=job_id,
        event_type="human_review_rejected",
        data={"by": user_email, "note": note, "reason_code": code},
        actor={"provider": "employee", "conversation_key": user_email},
        trace_id=None,
    )
    return result


async def regenerate_human_reply(
    settings: Settings,
    db: MongoDBHandle,
    *,
    job: dict[str, Any],
    user_email: str,
) -> dict[str, Any]:
    job_id = str(job.get("_id") or "")
    status = str(job.get("status") or "")
    if status not in HUMAN_ACTIONABLE_STATUSES:
        raise ValueError(f"Régénération impossible pour le statut « {status} »")

    message_text = _message_text_from_job(job)
    if not message_text:
        raise ValueError("Texte du message introuvable pour régénérer une réponse")

    job_type = str(job.get("job_type") or "")
    provider = "outlook" if job_type == "outlook_incoming" else "gmail"
    prev = job.get("result") if isinstance(job.get("result"), dict) else {}
    prev_llm = prev.get("llm_reply") if isinstance(prev.get("llm_reply"), dict) else {}
    prev_text = str(prev_llm.get("reply_text") or "").strip()

    llm_reply = await asyncio.to_thread(
        generate_reply,
        settings=settings,
        provider=provider,
        message_text=message_text,
        extra_context={
            "regenerate": True,
            "previous_reply": prev_text[:2000] if prev_text else None,
            "instruction": "Propose une version différente, plus claire et professionnelle.",
        },
    )
    reply_dump = llm_reply.model_dump() if hasattr(llm_reply, "model_dump") else dict(llm_reply)

    new_result = dict(prev) if prev else {}
    new_result["llm_reply"] = reply_dump
    new_result["reply_text"] = str(reply_dump.get("reply_text") or "")
    new_result["regenerated_by"] = user_email
    new_result["regenerated"] = True

    await update_job_result(db, job_id=job_id, status=status, result=new_result, last_error=None)
    await add_audit_v2(
        db,
        job_id=job_id,
        event_type="human_review_regenerated",
        data={"by": user_email},
        actor={"provider": "employee", "conversation_key": user_email},
        trace_id=None,
    )
    return {
        "reply_text": str(reply_dump.get("reply_text") or ""),
        "confidence": reply_dump.get("confidence"),
        "why": reply_dump.get("why"),
        "status": status,
    }
