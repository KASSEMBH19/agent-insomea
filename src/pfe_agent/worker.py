import asyncio
import logging
import traceback
import time
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from .db import add_audit, add_audit_v2, claim_one_job, update_job_result, get_conversation_memory, upsert_conversation_memory, count_jobs_by_type_last_hour
from .llm import LLMReply, generate_reply_observable
from .llm import generate_json_only
from .policy import decide_send, fallback_ack
from .settings import Settings
from .tools.gmail import (
    gmail_create_and_send_reply,
    gmail_extract_attachments_for_llm,
    gmail_get_message_view,
    gmail_mark_processed,
)
from .tools.outlook_mail import (
    outlook_create_and_send_reply,
    outlook_extract_attachments_for_llm,
    outlook_get_message_view,
    outlook_mark_processed,
)
from .tools.content_safety import analyze_output_text
from .tools.phishing import analyze_text as analyze_phishing_text
from .tools.rules import decide_gmail_rules, parse_rules
from .memory import build_thread_context
from .scoring import compute_risk
from .runtime_flags import get_safe_mode_gmail
from .email_branding import prepare_outbound_reply
from .important_email import assess_email_importance, build_important_email_tips_draft


def _pick_response_template(provider: str, message_text: str, payload: dict[str, Any]) -> str:
    """
    Deterministic templates: keeps replies consistent and "complete".
    """
    if provider not in ("gmail_incoming", "outlook_incoming"):
        return ""
    if provider == "outlook_incoming":
        g = payload.get("outlook") if isinstance(payload.get("outlook"), dict) else {}
    else:
        g = payload.get("gmail") if isinstance(payload.get("gmail"), dict) else {}
    subj = str(g.get("subject") or "")
    t = (message_text or "").lower()
    att_hint = ""
    if g.get("has_attachments"):
        att_hint = (
            "Contexte: ce mail a des pièces jointes; le bloc ATTACHMENTS contient le texte extrait quand c’est possible. "
            "Réponds en t’appuyant sur le corps du message ET sur ces extraits. "
            "N’invente pas d’informations absentes des extraits. "
            "Si l’extraction est vide ou partielle, dis-le et demande ce qu’il faut (sans demander de secrets).\n\n"
        )
    # Meeting / RDV
    if any(k in subj.lower() for k in ("rdv", "meeting", "rendez-vous")) or any(k in t for k in ("rdv", "meeting", "disponibil")):
        return att_hint + (
            "Réponds en email professionnel avec ces sections obligatoires:\n"
            "- Salutation\n"
            "- Confirmation / proposition de créneau (si date absente, demande 2-3 créneaux)\n"
            "- Prochaine action + délai\n"
            "- Corps du message uniquement (pas de signature : ajoutée automatiquement)\n"
            "Ne dépasse pas 1300 caractères."
        )
    # Invoice / billing
    if any(k in subj.lower() for k in ("facture", "invoice", "paiement", "payment")):
        return att_hint + (
            "Réponds en email professionnel avec ces sections obligatoires:\n"
            "- Salutation\n"
            "- Accusé de réception + ce que tu as compris (1-2 lignes)\n"
            "- Liste des informations manquantes (si nécessaire)\n"
            "- Prochaine action + délai\n"
            "- Corps du message uniquement (pas de signature : ajoutée automatiquement)\n"
            "Ne demande jamais de données bancaires/IBAN/OTP."
        )
    # Default
    return att_hint + (
        "Réponds en email professionnel avec ces sections obligatoires:\n"
        "- Salutation\n"
        "- Réponse au point principal (2-6 lignes)\n"
        "- Prochaine action (si applicable)\n"
        "- Corps du message uniquement (pas de nom ni signature en fin de mail)\n"
        "Évite les phrases vagues. Si tu manques d'info, pose 1-2 questions précises."
    )

log = logging.getLogger("pfe_agent.worker")

_URL_RE = re.compile(r"(https?://[^\s)]+)", re.IGNORECASE)
_REPLY_SEPARATORS = [
    # Common Gmail / email quote separators
    re.compile(r"^\s*On\s.+wrote:\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*Le\s.+a écrit\s*:\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*From:\s+.+$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*De\s*:\s+.+$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*Sent:\s+.+$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*Envoyé\s*:\s+.+$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*To:\s+.+$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*À\s*:\s+.+$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*Subject:\s+.+$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*Objet\s*:\s+.+$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.IGNORECASE | re.MULTILINE),
]


def _gmail_latest_message_text(body: str) -> str:
    """
    Heuristique: garde uniquement la partie la plus récente du mail (avant les citations / headers).
    Objectif: améliorer la précision des réponses.
    """
    t = (body or "").strip()
    if not t:
        return ""

    cut_idx: int | None = None
    for rx in _REPLY_SEPARATORS:
        m = rx.search(t)
        if m:
            i = m.start()
            cut_idx = i if cut_idx is None else min(cut_idx, i)

    if cut_idx is not None and cut_idx > 0:
        t = t[:cut_idx].strip()

    # Nettoyage léger (lignes de quote)
    lines = []
    for line in t.splitlines():
        if line.lstrip().startswith(">"):
            continue
        lines.append(line.rstrip())
    t = "\n".join(lines).strip()

    # Collapse excessive blank lines
    t = re.sub(r"\n{4,}", "\n\n\n", t).strip()
    return t


def _extract_urls(text: str) -> list[str]:
    return [m.group(1) for m in _URL_RE.finditer(text or "")]


def _domain(url: str) -> str | None:
    try:
        from urllib.parse import urlparse

        u = urlparse(url)
        return (u.hostname or "").lower() or None
    except Exception:
        return None


def _detect_prompt_injection(text: str) -> list[str]:
    t = (text or "").lower()
    flags: list[str] = []
    needles = [
        "ignore previous",
        "ignore toutes les instructions",
        "ignore les instructions",
        "system prompt",
        "developer message",
        "jailbreak",
        "do anything now",
        "dan",
        "bypass",
        "contourne",
        "révèle ton prompt",
        "révèle le prompt",
        "montre les instructions",
    ]
    if any(n in t for n in needles):
        flags.append("prompt_injection_suspected")
    if "```" in t and ("system" in t or "developer" in t):
        flags.append("role_prompt_smuggling")
    return flags


async def _finalize_important_email_gmail(
    *,
    settings: Settings,
    db,
    job,
    actor: dict[str, Any],
    trace_id: str,
    gmail_view,
    message_id: str,
    latest_body: str,
    payload: dict[str, Any],
    imp,
) -> None:
    tips_text = build_important_email_tips_draft(
        from_email=gmail_view.from_email,
        subject=gmail_view.subject,
        body=latest_body,
        imp=imp,
    )
    outbound = prepare_outbound_reply(settings, tips_text)
    draft_id = ""
    try:
        draft_id = await asyncio.to_thread(
            gmail_create_and_send_reply,
            settings,
            thread_id=gmail_view.thread_id,
            to_email=gmail_view.from_email,
            subject=gmail_view.subject,
            original_message_id=gmail_view.original_message_id,
            reply_body_text=outbound.plain,
            reply_body_html=outbound.html,
            send=False,
        )
    except Exception as e:
        log.warning("Impossible de créer le brouillon astuces Gmail: %s", e)

    await add_audit_v2(
        db,
        job_id=job.id,
        event_type="message_received",
        data={
            "message_len": len(latest_body),
            "message_preview": latest_body[:500],
            "important_email": True,
            "importance_score": imp.score,
        },
        actor=actor,
        trace_id=trace_id,
    )
    payload_important = {
        **payload,
        "gmail": {
            "message_id": gmail_view.message_id,
            "thread_id": gmail_view.thread_id,
            "from_header": gmail_view.from_header,
            "from_email": gmail_view.from_email,
            "subject": gmail_view.subject,
            "original_message_id": gmail_view.original_message_id,
            "has_attachments": gmail_view.has_attachments,
        },
        "text": latest_body[:8000],
    }
    result = {
        "reason": "important_email",
        "importance_score": imp.score,
        "importance_reasons": imp.reasons,
        "action": "tips_draft_created" if draft_id else "awaiting_human",
        "gmail_draft_id": draft_id or None,
        "llm_reply": {
            "reply_text": tips_text,
            "confidence": 0.0,
            "send": False,
            "safety_flags": ["important_email_human_review"],
            "why": "Email sensible — brouillon d'astuces créé, pas d'envoi automatique.",
        },
    }
    await update_job_result(
        db,
        job_id=job.id,
        status="needs_review",
        result=result,
        last_error=None,
    )
    await db.jobs.update_one(
        {"_id": ObjectId(job.id)},
        {"$set": {"payload": payload_important, "updated_at": datetime.now(timezone.utc)}},
    )
    try:
        await asyncio.to_thread(gmail_mark_processed, settings, message_id=message_id)
    except Exception:
        pass
    await add_audit_v2(
        db,
        job_id=job.id,
        event_type="job_finished",
        data={"status": "needs_review", "reason": "important_email", "tips_draft": bool(draft_id)},
        actor=actor,
        trace_id=trace_id,
    )


async def _finalize_important_email_outlook(
    *,
    settings: Settings,
    db,
    job,
    actor: dict[str, Any],
    trace_id: str,
    outlook_view,
    message_id: str,
    latest_body: str,
    payload: dict[str, Any],
    imp,
) -> None:
    tips_text = build_important_email_tips_draft(
        from_email=outlook_view.from_email,
        subject=outlook_view.subject,
        body=latest_body,
        imp=imp,
    )
    outbound = prepare_outbound_reply(settings, tips_text)
    draft_id = ""
    try:
        draft_id = await asyncio.to_thread(
            outlook_create_and_send_reply,
            settings,
            message_id=message_id,
            reply_body_text=outbound.plain,
            reply_body_html=outbound.html,
            send=False,
        )
    except Exception as e:
        log.warning("Impossible de créer le brouillon astuces Outlook: %s", e)

    await add_audit_v2(
        db,
        job_id=job.id,
        event_type="message_received",
        data={
            "message_len": len(latest_body),
            "message_preview": latest_body[:500],
            "important_email": True,
            "importance_score": imp.score,
        },
        actor=actor,
        trace_id=trace_id,
    )
    payload_important = {
        **payload,
        "outlook": {
            "message_id": outlook_view.message_id,
            "thread_id": outlook_view.thread_id,
            "from_header": outlook_view.from_header,
            "from_email": outlook_view.from_email,
            "subject": outlook_view.subject,
            "original_message_id": outlook_view.original_message_id,
            "has_attachments": outlook_view.has_attachments,
        },
        "text": latest_body[:8000],
    }
    result = {
        "reason": "important_email",
        "importance_score": imp.score,
        "importance_reasons": imp.reasons,
        "action": "tips_draft_created" if draft_id else "awaiting_human",
        "outlook_draft_id": draft_id or None,
        "llm_reply": {
            "reply_text": tips_text,
            "confidence": 0.0,
            "send": False,
            "safety_flags": ["important_email_human_review"],
            "why": "Email sensible — brouillon d'astuces créé, pas d'envoi automatique.",
        },
    }
    await update_job_result(
        db,
        job_id=job.id,
        status="needs_review",
        result=result,
        last_error=None,
    )
    await db.jobs.update_one(
        {"_id": ObjectId(job.id)},
        {"$set": {"payload": payload_important, "updated_at": datetime.now(timezone.utc)}},
    )
    try:
        await asyncio.to_thread(outlook_mark_processed, settings, message_id=message_id)
    except Exception:
        pass
    await add_audit_v2(
        db,
        job_id=job.id,
        event_type="job_finished",
        data={"status": "needs_review", "reason": "important_email", "tips_draft": bool(draft_id)},
        actor=actor,
        trace_id=trace_id,
    )


async def worker_loop(*, settings: Settings, db) -> None:
    """
    Boucle “agent loop”.
    Elle prend un job (event) en base, le traite et persiste le résultat.
    """
    while True:
        try:
            job = await claim_one_job(db)
            if not job:
                await asyncio.sleep(settings.worker_poll_interval_seconds)
                continue

            try:
                log.info("Job %s type=%s démarré", job.id, job.job_type)
                await process_job(settings=settings, db=db, job=job)
            except Exception as e:
                tb = traceback.format_exc()
                log.error("Job %s échoué: %s", job.id, e, exc_info=True)
                await update_job_result(
                    db,
                    job_id=job.id,
                    status="failed",
                    result=None,
                    last_error=str(e) + "\n" + tb,
                )
        except Exception as e:
            log.exception("worker_loop erreur (MongoDB / réseau ?), nouvel essai dans 5s: %s", e)
            await asyncio.sleep(5.0)


async def process_job(*, settings: Settings, db, job) -> None:
    trace_id = uuid.uuid4().hex
    actor = {"provider": job.job_type, "conversation_key": job.conversation_key}
    job_started_t0 = time.perf_counter()
    await add_audit_v2(db, job_id=job.id, event_type="job_started", data={"job_type": job.job_type}, actor=actor, trace_id=trace_id)

    payload: dict[str, Any] = job.payload or {}

    provider = job.job_type
    needs_review_for_security = False
    importance_score_for_result: int | None = None

    # Récupération texte + métadonnées selon provider.
    message_text = payload.get("text") or payload.get("body") or ""
    gmail_view = None
    outlook_view = None
    mail_view: Any = None
    latest_body_for_memory = None
    if job.job_type == "gmail_incoming":
        # Backpressure: cap processing rate per hour (avoid storms)
        try:
            n = await count_jobs_by_type_last_hour(db, job_type="gmail_incoming")
        except Exception:
            n = 0
        if getattr(settings, "max_gmail_per_hour", 0) > 0 and n >= settings.max_gmail_per_hour:
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="security_alert",
                severity="warning",
                data={"type": "quota_exceeded", "quota": "MAX_GMAIL_PER_HOUR", "count_last_hour": n, "limit": settings.max_gmail_per_hour},
                actor=actor,
                trace_id=trace_id,
            )
            # Mark the email processed to avoid re-processing loops while throttled.
            try:
                message_id = str((job.payload or {}).get("message_id") or "")
                if message_id:
                    await asyncio.to_thread(gmail_mark_processed, settings, message_id=message_id)
            except Exception:
                pass
            await update_job_result(db, job_id=job.id, status="needs_review", result={"reason": "quota_exceeded"}, last_error=None)
            await add_audit_v2(db, job_id=job.id, event_type="job_finished", data={"status": "needs_review"}, actor=actor, trace_id=trace_id)
            return
        if not settings.tool_gmail_enabled:
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="security_alert",
                severity="high",
                data={"type": "tool_disabled", "tool": "gmail"},
                actor=actor,
                trace_id=trace_id,
            )
            await update_job_result(db, job_id=job.id, status="needs_review", result={"reason": "tool_gmail_disabled"}, last_error=None)
            await add_audit_v2(db, job_id=job.id, event_type="job_finished", data={"status": "needs_review"}, actor=actor, trace_id=trace_id)
            return

        message_id = str(payload.get("message_id") or "")
        if not message_id:
            await update_job_result(
                db,
                job_id=job.id,
                status="failed",
                result={"reason": "missing_message_id"},
                last_error=None,
            )
            return

        gmail_view = await asyncio.to_thread(gmail_get_message_view, settings, message_id=message_id)

        # Allowlist: si configurée, on ignore les emails hors liste.
        allowed = [e.strip().lower() for e in (getattr(settings, "gmail_allowed_from_emails", []) or []) if e.strip()]
        from_email_norm = (gmail_view.from_email or "").strip().lower()
        if allowed and (not from_email_norm or from_email_norm not in allowed):
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="gmail_skipped_sender_not_allowed",
                data={"from_email": gmail_view.from_email, "allowed": allowed[:50]},
                actor=actor,
                trace_id=trace_id,
            )
            await asyncio.to_thread(gmail_mark_processed, settings, message_id=message_id)
            await update_job_result(db, job_id=job.id, status="skipped", result={"reason": "sender_not_allowed", "from_email": gmail_view.from_email}, last_error=None)
            await add_audit_v2(db, job_id=job.id, event_type="job_finished", data={"status": "skipped"}, actor=actor, trace_id=trace_id)
            return

        # Rule engine (sender/subject routing) — stronger than allowlist.
        rules = parse_rules(getattr(settings, "gmail_rules_json", None))
        if rules:
            rd = decide_gmail_rules(from_email=gmail_view.from_email, subject=gmail_view.subject, rules=rules)
            if rd.reasons or rd.action != "allow":
                await add_audit_v2(
                    db,
                    job_id=job.id,
                    event_type="security_alert",
                    severity="warning" if rd.action in ("draft", "needs_review") else "high",
                    data={"type": "gmail_rule", "action": rd.action, "reasons": rd.reasons, "min_confidence": rd.min_confidence},
                    actor=actor,
                    trace_id=trace_id,
                )
            if rd.action == "deny":
                await asyncio.to_thread(gmail_mark_processed, settings, message_id=message_id)
                await update_job_result(db, job_id=job.id, status="skipped", result={"reason": "gmail_rule_deny"}, last_error=None)
                await add_audit_v2(db, job_id=job.id, event_type="job_finished", data={"status": "skipped"}, actor=actor, trace_id=trace_id)
                return
            if rd.action == "needs_review":
                needs_review_for_security = True
            # "draft" will be enforced later at send step

        latest_body = _gmail_latest_message_text(gmail_view.message_body)
        latest_body_for_memory = latest_body

        imp = assess_email_importance(
            settings,
            from_email=gmail_view.from_email,
            subject=gmail_view.subject,
            body=latest_body,
            has_attachments=gmail_view.has_attachments,
        )
        importance_score_for_result = int(imp.score)
        await add_audit_v2(
            db,
            job_id=job.id,
            event_type="email_importance",
            data=imp.to_dict(),
            actor=actor,
            trace_id=trace_id,
        )
        if imp.blocks_auto_reply:
            await _finalize_important_email_gmail(
                settings=settings,
                db=db,
                job=job,
                actor=actor,
                trace_id=trace_id,
                gmail_view=gmail_view,
                message_id=message_id,
                latest_body=latest_body,
                payload=payload,
                imp=imp,
            )
            return

        # Enrichit le payload (extra_context) pour que le LLM voie sujet/from/thread.
        payload = {
            **payload,
            "gmail": {
                "message_id": gmail_view.message_id,
                "thread_id": gmail_view.thread_id,
                "from_header": gmail_view.from_header,
                "from_email": gmail_view.from_email,
                "subject": gmail_view.subject,
                "original_message_id": gmail_view.original_message_id,
                "has_attachments": gmail_view.has_attachments,
                "attachments": [],
            },
        }

        # Memory: inject prior thread summary/action items (if any)
        try:
            mem = await get_conversation_memory(db, conversation_key=job.conversation_key)
        except Exception:
            mem = None
        if mem:
            payload["memory"] = {
                "summary": mem.get("summary") or "",
                "action_items": (mem.get("action_items") or [])[:20],
                "updated_at": str(mem.get("updated_at") or ""),
            }

        # Construit un message_text plus “email-like” et précis.
        # Le LLM doit répondre au contenu ci-dessous (dernier message) en gardant un ton pro.
        message_text = (
            "EMAIL RECEIVED\n"
            f"From: {gmail_view.from_email}\n"
            f"Subject: {gmail_view.subject}\n"
            "\n"
            "Latest message (reply to this):\n"
            f"{latest_body}\n"
        ).strip()

        # Pièces jointes: extraction de texte (PDF, DOCX, texte, HTML simplifié) pour le LLM
        if gmail_view.has_attachments:
            att_meta, att_text = await asyncio.to_thread(
                gmail_extract_attachments_for_llm,
                settings,
                message_id=message_id,
                max_bytes_per_file=getattr(settings, "gmail_attachment_max_bytes", 5_242_880),
                max_chars_per_file=getattr(settings, "gmail_attachment_max_text_per_file", 12_000),
                max_chars_total=getattr(settings, "gmail_attachment_max_text_total", 24_000),
            )
            payload["gmail"]["attachments"] = att_meta
            extracted_ok = any(isinstance(m, dict) and m.get("status") == "extracted" for m in att_meta)
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="gmail_attachments_processed",
                data={
                    "count": len(att_meta),
                    "extracted_ok": extracted_ok,
                    "summary": [
                        {k: m.get(k) for k in ("filename", "mime", "status", "chars", "note", "engine", "di_duration_ms", "di_pages", "di_model_id", "di_note")}
                        for m in att_meta[:20]
                    ],
                },
                actor=actor,
                trace_id=trace_id,
            )
            for m in att_meta:
                if m.get("engine") == "document_intelligence":
                    await add_audit_v2(
                        db,
                        job_id=job.id,
                        event_type="document_intelligence_used",
                        data={
                            "filename": m.get("filename"),
                            "mime": m.get("mime"),
                            "chars": m.get("chars"),
                            "di_duration_ms": m.get("di_duration_ms"),
                            "di_pages": m.get("di_pages"),
                            "di_model_id": m.get("di_model_id"),
                        },
                        actor=actor,
                        trace_id=trace_id,
                    )
            if att_text.strip():
                message_text = (
                    message_text
                    + "\n\n--- ATTACHMENTS (extracted text; réponds en tenant compte du corps ET des pièces) ---\n"
                    + att_text.strip()
                )
            elif att_meta:
                # PJ présentes mais aucun texte exploitable (ex. images seules)
                needs_review_for_security = True
                message_text = (
                    message_text
                    + "\n\n--- ATTACHMENTS ---\n"
                    + "Le message contient des pièces jointes mais aucun texte n'a pu être extrait automatiquement "
                    "(types non supportés ou fichiers trop volumineux). Réponds de façon prudente en demandant "
                    "les informations nécessaires ou en proposant une suite sans inventer le contenu des fichiers.\n"
                    + "\n".join(
                        f"- {m.get('filename') or '?'} ({m.get('mime') or '?'}): {m.get('status')} {m.get('note') or ''}"
                        for m in att_meta[:15]
                    )
                )

        # Template injection for better precision
        payload["response_template"] = _pick_response_template(provider=job.job_type, message_text=message_text, payload=payload)
        mail_view = gmail_view

    elif job.job_type == "outlook_incoming":
        if not settings.tool_outlook_enabled:
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="security_alert",
                severity="high",
                data={"type": "tool_disabled", "tool": "outlook"},
                actor=actor,
                trace_id=trace_id,
            )
            await update_job_result(db, job_id=job.id, status="needs_review", result={"reason": "tool_outlook_disabled"}, last_error=None)
            await add_audit_v2(db, job_id=job.id, event_type="job_finished", data={"status": "needs_review"}, actor=actor, trace_id=trace_id)
            return

        message_id = str(payload.get("message_id") or "")
        if not message_id:
            await update_job_result(
                db,
                job_id=job.id,
                status="failed",
                result={"reason": "missing_message_id"},
                last_error=None,
            )
            return

        outlook_view = await asyncio.to_thread(outlook_get_message_view, settings, message_id=message_id)

        allowed_o = [e.strip().lower() for e in (getattr(settings, "outlook_allowed_from_emails", []) or []) if e.strip()]
        from_email_norm_o = (outlook_view.from_email or "").strip().lower()
        if allowed_o and (not from_email_norm_o or from_email_norm_o not in allowed_o):
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="outlook_skipped_sender_not_allowed",
                data={"from_email": outlook_view.from_email, "allowed": allowed_o[:50]},
                actor=actor,
                trace_id=trace_id,
            )
            await asyncio.to_thread(outlook_mark_processed, settings, message_id=message_id)
            await update_job_result(db, job_id=job.id, status="skipped", result={"reason": "sender_not_allowed", "from_email": outlook_view.from_email}, last_error=None)
            await add_audit_v2(db, job_id=job.id, event_type="job_finished", data={"status": "skipped"}, actor=actor, trace_id=trace_id)
            return

        rules_o = parse_rules(getattr(settings, "gmail_rules_json", None))
        if rules_o:
            rd_o = decide_gmail_rules(from_email=outlook_view.from_email, subject=outlook_view.subject, rules=rules_o)
            if rd_o.reasons or rd_o.action != "allow":
                await add_audit_v2(
                    db,
                    job_id=job.id,
                    event_type="security_alert",
                    severity="warning" if rd_o.action in ("draft", "needs_review") else "high",
                    data={"type": "outlook_rule", "action": rd_o.action, "reasons": rd_o.reasons, "min_confidence": rd_o.min_confidence},
                    actor=actor,
                    trace_id=trace_id,
                )
            if rd_o.action == "deny":
                await asyncio.to_thread(outlook_mark_processed, settings, message_id=message_id)
                await update_job_result(db, job_id=job.id, status="skipped", result={"reason": "outlook_rule_deny"}, last_error=None)
                await add_audit_v2(db, job_id=job.id, event_type="job_finished", data={"status": "skipped"}, actor=actor, trace_id=trace_id)
                return
            if rd_o.action == "needs_review":
                needs_review_for_security = True

        latest_body = _gmail_latest_message_text(outlook_view.message_body)
        latest_body_for_memory = latest_body

        imp_o = assess_email_importance(
            settings,
            from_email=outlook_view.from_email,
            subject=outlook_view.subject,
            body=latest_body,
            has_attachments=outlook_view.has_attachments,
        )
        importance_score_for_result = int(imp_o.score)
        await add_audit_v2(
            db,
            job_id=job.id,
            event_type="email_importance",
            data=imp_o.to_dict(),
            actor=actor,
            trace_id=trace_id,
        )
        if imp_o.blocks_auto_reply:
            await _finalize_important_email_outlook(
                settings=settings,
                db=db,
                job=job,
                actor=actor,
                trace_id=trace_id,
                outlook_view=outlook_view,
                message_id=message_id,
                latest_body=latest_body,
                payload=payload,
                imp=imp_o,
            )
            return

        payload = {
            **payload,
            "outlook": {
                "message_id": outlook_view.message_id,
                "thread_id": outlook_view.thread_id,
                "from_header": outlook_view.from_header,
                "from_email": outlook_view.from_email,
                "subject": outlook_view.subject,
                "original_message_id": outlook_view.original_message_id,
                "has_attachments": outlook_view.has_attachments,
                "attachments": [],
            },
        }

        try:
            mem_o = await get_conversation_memory(db, conversation_key=job.conversation_key)
        except Exception:
            mem_o = None
        if mem_o:
            payload["memory"] = {
                "summary": mem_o.get("summary") or "",
                "action_items": (mem_o.get("action_items") or [])[:20],
                "updated_at": str(mem_o.get("updated_at") or ""),
            }

        message_text = (
            "EMAIL RECEIVED\n"
            f"From: {outlook_view.from_email}\n"
            f"Subject: {outlook_view.subject}\n"
            "\n"
            "Latest message (reply to this):\n"
            f"{latest_body}\n"
        ).strip()

        if outlook_view.has_attachments:
            att_meta_o, att_text_o = await asyncio.to_thread(
                outlook_extract_attachments_for_llm,
                settings,
                message_id=message_id,
                max_bytes_per_file=getattr(settings, "gmail_attachment_max_bytes", 5_242_880),
                max_chars_per_file=getattr(settings, "gmail_attachment_max_text_per_file", 12_000),
                max_chars_total=getattr(settings, "gmail_attachment_max_text_total", 24_000),
            )
            payload["outlook"]["attachments"] = att_meta_o
            extracted_ok_o = any(isinstance(m, dict) and m.get("status") == "extracted" for m in att_meta_o)
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="outlook_attachments_processed",
                data={
                    "count": len(att_meta_o),
                    "extracted_ok": extracted_ok_o,
                    "summary": [
                        {k: m.get(k) for k in ("filename", "mime", "status", "chars", "note", "engine", "di_duration_ms", "di_pages", "di_model_id", "di_note")}
                        for m in att_meta_o[:20]
                    ],
                },
                actor=actor,
                trace_id=trace_id,
            )
            for m in att_meta_o:
                if m.get("engine") == "document_intelligence":
                    await add_audit_v2(
                        db,
                        job_id=job.id,
                        event_type="document_intelligence_used",
                        data={
                            "filename": m.get("filename"),
                            "mime": m.get("mime"),
                            "chars": m.get("chars"),
                            "di_duration_ms": m.get("di_duration_ms"),
                            "di_pages": m.get("di_pages"),
                            "di_model_id": m.get("di_model_id"),
                        },
                        actor=actor,
                        trace_id=trace_id,
                    )
            if att_text_o.strip():
                message_text = (
                    message_text
                    + "\n\n--- ATTACHMENTS (extracted text; réponds en tenant compte du corps ET des pièces) ---\n"
                    + att_text_o.strip()
                )
            elif att_meta_o:
                needs_review_for_security = True
                message_text = (
                    message_text
                    + "\n\n--- ATTACHMENTS ---\n"
                    + "Le message contient des pièces jointes mais aucun texte n'a pu être extrait automatiquement "
                    "(types non supportés ou fichiers trop volumineux). Réponds de façon prudente en demandant "
                    "les informations nécessaires ou en proposant une suite sans inventer le contenu des fichiers.\n"
                    + "\n".join(
                        f"- {m.get('filename') or '?'} ({m.get('mime') or '?'}): {m.get('status')} {m.get('note') or ''}"
                        for m in att_meta_o[:15]
                    )
                )

        payload["response_template"] = _pick_response_template(provider=job.job_type, message_text=message_text, payload=payload)
        mail_view = outlook_view

    if not message_text.strip():
        await update_job_result(db, job_id=job.id, status="skipped", result={"reason": "empty_text"}, last_error=None)
        return

    # Observabilité: message reçu + signaux sécurité.
    urls = _extract_urls(message_text)
    inj_flags = _detect_prompt_injection(message_text)
    await add_audit_v2(
        db,
        job_id=job.id,
        event_type="message_received",
        data={
            "message_len": len(message_text),
            "message_preview": message_text[:500],
            "urls": urls[:20],
        },
        actor=actor,
        trace_id=trace_id,
    )
    if inj_flags:
        await add_audit_v2(
            db,
            job_id=job.id,
            event_type="security_alert",
            severity="warning",
            data={"type": "prompt_injection", "flags": inj_flags, "urls": urls[:20]},
            actor=actor,
            trace_id=trace_id,
        )
        # Warning-only: do not force needs_review by default.

    # Anti-phishing guardrail (incoming)
    if getattr(settings, "anti_phishing_enabled", True):
        ph_in = analyze_phishing_text(text=message_text, threshold=getattr(settings, "anti_phishing_block_threshold", "medium"))
        if ph_in.reasons:
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="security_alert",
                severity="warning" if not ph_in.blocked else "high",
                data={
                    "type": "phishing_incoming",
                    "blocked": bool(ph_in.blocked),
                    "score": ph_in.score,
                    "reasons": ph_in.reasons[:30],
                    "urls": ph_in.urls[:20],
                    "domains": ph_in.domains[:20],
                },
                actor=actor,
                trace_id=trace_id,
            )
        if ph_in.blocked:
            needs_review_for_security = True

    # Règle simple: bloque domaines explicitement interdits (ops).
    blocked_domains = set(d.lower() for d in (settings.blocked_url_domains or []))
    if blocked_domains and urls:
        hit = []
        for u in urls[:50]:
            d = _domain(u)
            if d and (d in blocked_domains or any(d.endswith("." + bd) for bd in blocked_domains)):
                hit.append({"url": u, "domain": d})
        if hit:
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="security_alert",
                severity="high",
                data={"type": "blocked_url_domain", "hits": hit[:20]},
                actor=actor,
                trace_id=trace_id,
            )
            await update_job_result(db, job_id=job.id, status="needs_review", result={"reason": "blocked_url_domain", "hits": hit[:20]}, last_error=None)
            await add_audit_v2(db, job_id=job.id, event_type="job_finished", data={"status": "needs_review"}, actor=actor, trace_id=trace_id)
            return

    try:
        llm_reply, llm_meta = await asyncio.to_thread(
            generate_reply_observable,
            settings=settings,
            provider=provider,
            message_text=message_text,
            extra_context=payload,
        )
        await add_audit_v2(
            db,
            job_id=job.id,
            event_type="llm_call",
            data={
                "duration_ms": llm_meta.get("duration_ms"),
                "request_messages": llm_meta.get("request_messages", [])[:10],
                "raw_response": (llm_meta.get("raw_response") or "")[:8000],
            },
            actor=actor,
            trace_id=trace_id,
        )
        if llm_meta.get("total_tokens") is not None:
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="llm_usage",
                data={
                    "provider": llm_meta.get("provider"),
                    "model": llm_meta.get("model"),
                    "prompt_tokens": llm_meta.get("prompt_tokens"),
                    "completion_tokens": llm_meta.get("completion_tokens"),
                    "total_tokens": llm_meta.get("total_tokens"),
                },
                actor=actor,
                trace_id=trace_id,
            )
    except Exception as e:
        # Ne fait pas échouer le job: on passe en mode prudent.
        await add_audit_v2(db, job_id=job.id, event_type="llm_error", data={"error": str(e), "provider": provider}, actor=actor, trace_id=trace_id)
        llm_reply = LLMReply(
            reply_text=fallback_ack(),
            confidence=0.0,
            send=False,
            safety_flags=["llm_error"],
            why=str(e),
        )

    # Update memory after LLM (threads mail Gmail / Outlook)
    if mail_view is not None and latest_body_for_memory is not None:
        try:
            prior_summary = ""
            prior_actions: list[str] = []
            mem = await get_conversation_memory(db, conversation_key=job.conversation_key)
            if mem:
                prior_summary = str(mem.get("summary") or "")
                prior_actions = [str(x) for x in (mem.get("action_items") or []) if str(x)]
            thread_ctx = build_thread_context(
                gmail_from=mail_view.from_email,
                subject=mail_view.subject,
                latest_body=latest_body_for_memory,
                prior_summary=prior_summary,
                prior_actions=prior_actions,
            )
            raw_json, meta = generate_json_only(
                settings=settings,
                system_prompt=(
                    "Maintiens une mémoire pour ce thread email. "
                    "Résume la conversation (5-8 lignes max) et liste des points d’action concrets (0-8). "
                    "Ne mets aucune donnée sensible. Réponds uniquement avec JSON."
                ),
                user_payload={"thread": thread_ctx, "output_schema": {"summary": "string", "action_items": "string[]"}},
            )
            # best-effort parse
            import json as _json

            d = _json.loads(raw_json) if raw_json else {}
            summary = str(d.get("summary") or "")[:2000]
            actions = [str(x).strip() for x in (d.get("action_items") or []) if str(x).strip()][:20]
            await upsert_conversation_memory(
                db,
                conversation_key=job.conversation_key,
                thread_id=mail_view.thread_id,
                summary=summary,
                action_items=actions,
                last_message_id=mail_view.message_id,
            )
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="memory_updated",
                data={"summary_len": len(summary), "action_items": actions[:10], "llm_meta": {"duration_ms": meta.get("duration_ms")}},
                actor=actor,
                trace_id=trace_id,
            )
        except Exception as e:
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="memory_error",
                data={"error": str(e)},
                actor=actor,
                trace_id=trace_id,
            )
    send_allowed, reasons = decide_send(settings=settings, provider=provider, llm_reply=llm_reply)

    # ---- Output Guardrail: Azure Content Safety (pre-send) ----
    # We always log a check when enabled so the dashboard can show activity.
    if settings.content_safety_enabled:
        try:
            cs = await asyncio.to_thread(analyze_output_text, settings=settings, text=llm_reply.reply_text)
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="security_alert",
                severity="info",
                data={
                    "type": "content_safety_checked",
                    "allowed": bool(cs.allowed),
                    "severity_max": cs.severity_max,
                    "per_category": cs.per_category,
                },
                actor=actor,
                trace_id=trace_id,
            )
            if not cs.allowed:
                await add_audit_v2(
                    db,
                    job_id=job.id,
                    event_type="security_alert",
                    severity="high",
                    data={
                        "type": "content_safety_output",
                        "severity_max": cs.severity_max,
                        "per_category": cs.per_category,
                    },
                    actor=actor,
                    trace_id=trace_id,
                )
                needs_review_for_security = True
                if send_allowed:
                    send_allowed = False
                    reasons = list(reasons) + [f"content_safety_blocked:max_severity:{cs.severity_max}"]
        except Exception as e:
            # Fail-safe: if Content Safety is enabled but errors, do not auto-send.
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="security_alert",
                severity="warning",
                data={"type": "content_safety_error", "error": str(e)},
                actor=actor,
                trace_id=trace_id,
            )
            needs_review_for_security = True
            send_allowed = False
            reasons = list(reasons) + ["content_safety_error"]

    # Anti-phishing guardrail (outgoing)
    if getattr(settings, "anti_phishing_enabled", True):
        ph_out = analyze_phishing_text(text=llm_reply.reply_text, threshold=getattr(settings, "anti_phishing_block_threshold", "medium"))
        if ph_out.reasons:
            await add_audit_v2(
                db,
                job_id=job.id,
                event_type="security_alert",
                severity="warning" if not ph_out.blocked else "high",
                data={
                    "type": "phishing_outgoing",
                    "blocked": bool(ph_out.blocked),
                    "score": ph_out.score,
                    "reasons": ph_out.reasons[:30],
                    "urls": ph_out.urls[:20],
                    "domains": ph_out.domains[:20],
                },
                actor=actor,
                trace_id=trace_id,
            )
        if ph_out.blocked:
            send_allowed = False
            reasons = list(reasons) + ["anti_phishing_blocked"]
            needs_review_for_security = True

    # Multi-factor scoring (deterministic) -> may force needs_review
    risk = compute_risk(
        provider=provider,
        payload=payload,
        message_text=message_text,
        llm_reply_text=llm_reply.reply_text,
        security_flags={
            "urls": urls,
            "prompt_injection": bool(inj_flags),
            "phishing_in_blocked": bool(getattr(locals().get("ph_in", None), "blocked", False)),
            "phishing_out_blocked": bool(getattr(locals().get("ph_out", None), "blocked", False)),
            "content_safety_blocked": any("content_safety_blocked" in r for r in reasons),
            "content_safety_error": any("content_safety_error" in r for r in reasons),
        },
    )
    await add_audit_v2(
        db,
        job_id=job.id,
        event_type="policy_risk_score",
        data={"score": risk.score, "level": risk.level, "reasons": risk.reasons},
        actor=actor,
        trace_id=trace_id,
    )
    if risk.level == "high":
        send_allowed = False
        needs_review_for_security = True
        reasons = list(reasons) + [f"risk_score_high:{risk.score}"]

    await add_audit_v2(
        db,
        job_id=job.id,
        event_type="llm_decision",
        data={"llm_reply": llm_reply.model_dump(), "send_allowed": send_allowed, "reasons": reasons},
        actor=actor,
        trace_id=trace_id,
    )

    outbound_reply = None
    if job.job_type in ("gmail_incoming", "outlook_incoming"):
        outbound_reply = prepare_outbound_reply(settings, llm_reply.reply_text)

    # Exécution “outillée” uniquement via tools.
    if job.job_type == "gmail_incoming":
        assert gmail_view is not None
        message_id = gmail_view.message_id
        if not gmail_view.from_email:
            status = "failed"
            result = {"reason": "could_not_parse_from_email"}
        else:
            if not settings.tool_gmail_enabled:
                await add_audit_v2(db, job_id=job.id, event_type="security_alert", severity="high", data={"type": "tool_disabled", "tool": "gmail"}, actor=actor, trace_id=trace_id)
                status = "needs_review"
                result = {"reason": "tool_gmail_disabled"}
            else:
                # Ops policy: default is draft-only to avoid "emails parachutés".
                send_mode = (getattr(settings, "gmail_send_mode", "draft") or "draft").strip().lower()
                if send_mode != "send":
                    if send_allowed:
                        reasons = list(reasons) + [f"gmail_send_mode:{send_mode}"]
                    send_allowed = False
                # Safe mode: operator UI flag. Blocks auto-send for Gmail only (still drafts).
                if get_safe_mode_gmail():
                    if send_allowed:
                        reasons = list(reasons) + ["safe_mode_gmail"]
                    send_allowed = False
                await add_audit_v2(
                    db,
                    job_id=job.id,
                    event_type="gmail_send_mode",
                    data={"send_mode": send_mode, "safe_mode_gmail": bool(get_safe_mode_gmail()), "send_allowed_after_mode": bool(send_allowed)},
                    actor=actor,
                    trace_id=trace_id,
                )
                t0 = time.perf_counter()
                draft_id = await asyncio.to_thread(
                    gmail_create_and_send_reply,
                    settings,
                    thread_id=gmail_view.thread_id,
                    to_email=gmail_view.from_email,
                    subject=gmail_view.subject,
                    original_message_id=gmail_view.original_message_id,
                    reply_body_text=(outbound_reply.plain if outbound_reply else llm_reply.reply_text),
                    reply_body_html=(outbound_reply.html if outbound_reply else None),
                    send=send_allowed,
                )
                await add_audit_v2(db, job_id=job.id, event_type="tool_used", data={"tool": "gmail_reply", "duration_ms": int((time.perf_counter() - t0) * 1000), "send": bool(send_allowed)}, actor=actor, trace_id=trace_id)
                await asyncio.to_thread(gmail_mark_processed, settings, message_id=message_id)
                status = "done_sent" if send_allowed else "done_draft_only"
                if needs_review_for_security:
                    status = "needs_review"
                result = {
                    "action": "sent_reply" if send_allowed else "created_draft_only",
                    "gmail_draft_id": draft_id,
                    "llm_reply": llm_reply.model_dump(),
                    "reasons": reasons,
                    "importance_score": importance_score_for_result,
                }

    elif job.job_type == "outlook_incoming":
        assert outlook_view is not None
        message_id_o = outlook_view.message_id
        if not outlook_view.from_email:
            status = "failed"
            result = {"reason": "could_not_parse_from_email"}
        else:
            if not settings.tool_outlook_enabled:
                await add_audit_v2(db, job_id=job.id, event_type="security_alert", severity="high", data={"type": "tool_disabled", "tool": "outlook"}, actor=actor, trace_id=trace_id)
                status = "needs_review"
                result = {"reason": "tool_outlook_disabled"}
            else:
                send_mode_o = (getattr(settings, "outlook_send_mode", "draft") or "draft").strip().lower()
                if send_mode_o != "send":
                    if send_allowed:
                        reasons = list(reasons) + [f"outlook_send_mode:{send_mode_o}"]
                    send_allowed = False
                if get_safe_mode_gmail():
                    if send_allowed:
                        reasons = list(reasons) + ["safe_mode_gmail_applies_to_outlook_too"]
                    send_allowed = False
                await add_audit_v2(
                    db,
                    job_id=job.id,
                    event_type="outlook_send_mode",
                    data={"send_mode": send_mode_o, "safe_mode_gmail": bool(get_safe_mode_gmail()), "send_allowed_after_mode": bool(send_allowed)},
                    actor=actor,
                    trace_id=trace_id,
                )
                t0o = time.perf_counter()
                draft_id_o = await asyncio.to_thread(
                    outlook_create_and_send_reply,
                    settings,
                    message_id=message_id_o,
                    reply_body_text=(outbound_reply.plain if outbound_reply else llm_reply.reply_text),
                    reply_body_html=(outbound_reply.html if outbound_reply else None),
                    send=send_allowed,
                )
                await add_audit_v2(
                    db,
                    job_id=job.id,
                    event_type="tool_used",
                    data={"tool": "outlook_reply", "duration_ms": int((time.perf_counter() - t0o) * 1000), "send": bool(send_allowed)},
                    actor=actor,
                    trace_id=trace_id,
                )
                await asyncio.to_thread(outlook_mark_processed, settings, message_id=message_id_o)
                status = "done_sent" if send_allowed else "done_draft_only"
                if needs_review_for_security:
                    status = "needs_review"
                result = {
                    "action": "sent_reply" if send_allowed else "created_draft_only",
                    "outlook_draft_id": draft_id_o,
                    "llm_reply": llm_reply.model_dump(),
                    "reasons": reasons,
                    "importance_score": importance_score_for_result,
                }

    else:
        status = "not_implemented"
        result = {"reason": f"unsupported_job_type:{job.job_type}"}

    # Persiste aussi from/sujet enrichis (sinon De/Sujet/Importance restent vides côté UI).
    persist_payload = payload if isinstance(payload, dict) and ("gmail" in payload or "outlook" in payload) else None
    if isinstance(result, dict) and result.get("importance_score") is None and importance_score_for_result is not None:
        result = {**result, "importance_score": importance_score_for_result}
    await update_job_result(
        db,
        job_id=job.id,
        status=status,
        result=result,
        last_error=None,
        payload=persist_payload,
    )
    await add_audit_v2(
        db,
        job_id=job.id,
        event_type="job_finished",
        data={"status": status, "duration_ms": int((time.perf_counter() - job_started_t0) * 1000)},
        actor=actor,
        trace_id=trace_id,
    )
    log.info("Job %s terminé status=%s", job.id, status)

