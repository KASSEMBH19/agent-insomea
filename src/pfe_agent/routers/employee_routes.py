from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth.deps import require_employee
from ..auth.users import (
    change_user_password,
    collect_effective_mailboxes,
    find_user_by_id,
    update_user_delegation,
    update_user_display_name,
    update_user_supervised_mailbox,
    update_user_supervised_mailboxes,
    user_to_public,
)
from ..db import (
    add_audit_v2,
    count_employee_needs_review,
    employee_daily_stats,
    get_employee_job,
    get_job_by_id,
    list_employee_inbox_history,
)
from ..human_review import (
    REJECT_REASON_CODES,
    _default_reply_text,
    regenerate_human_reply,
    reject_human_review,
    send_human_reply,
)
from ..meeting_orchestrator import create_meeting_orchestrated
from ..settings import get_settings

log = logging.getLogger("pfe_agent.routers.employee")


class ProfileUpdateBody(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=120)
    supervised_mailbox: str | None = Field(None, max_length=200)
    supervised_mailboxes: list[str] | None = None
    delegate_email: str | None = Field(None, max_length=200)
    delegate_until: str | None = None  # ISO date/datetime or null to clear


class ChangePasswordBody(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8)


class MeetingCreateBody(BaseModel):
    objective: str = Field(..., min_length=5)
    duration_minutes: int = Field(60, ge=15, le=480)
    attendees: list[str] = Field(default_factory=list)
    timezone: str = Field("Europe/Paris")
    preferred_start: str | None = None
    preferred_date: str | None = None
    create_google_meet: bool = True


class HumanRejectBody(BaseModel):
    note: str | None = Field(None, max_length=2000)
    reason_code: str | None = Field(None, max_length=40)


class HumanEditSendBody(BaseModel):
    reply_text: str = Field(..., min_length=1, max_length=12000)
    note: str | None = Field(None, max_length=2000)


class BatchApproveBody(BaseModel):
    job_ids: list[str] = Field(..., min_length=1, max_length=30)
    note: str | None = Field(None, max_length=2000)


class BatchRejectBody(BaseModel):
    job_ids: list[str] = Field(..., min_length=1, max_length=30)
    note: str | None = Field(None, max_length=2000)
    reason_code: str | None = Field(None, max_length=40)


async def _employee_context(request: Request, get_db):
    user = await require_employee(request, get_db(request))
    db = get_db(request)
    doc = await find_user_by_id(db, user.id)
    if not doc:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    mailboxes = await collect_effective_mailboxes(db, doc)
    if not mailboxes:
        agent_mb = (get_settings().agent_mailbox_email or "").strip().lower() or None
        if agent_mb:
            updated = await update_user_supervised_mailbox(db, user.id, agent_mb)
            if updated:
                doc = updated
                mailboxes = await collect_effective_mailboxes(db, doc)
    supervised = mailboxes[0] if mailboxes else None
    return user, doc, supervised, mailboxes


def create_employee_router(*, get_db, get_app_state) -> APIRouter:
    router = APIRouter(prefix="/employee", tags=["employee"])

    @router.get("/status")
    async def employee_status(request: Request):
        user, doc, supervised, mailboxes = await _employee_context(request, get_db)
        state = get_app_state(request.app)
        from ..agent_status import build_agent_status

        payload = await build_agent_status(state, get_settings())
        return {
            "user": {
                "email": user.email,
                "role": user.role,
                "display_name": user.display_name,
                "supervised_mailbox": supervised,
                "supervised_mailboxes": mailboxes,
                "delegate_email": doc.get("delegate_email"),
                "delegate_until": doc.get("delegate_until").isoformat()
                if isinstance(doc.get("delegate_until"), datetime)
                else doc.get("delegate_until"),
            },
            "agent_online": payload["agent"]["online"],
            "gmail_poller_online": payload["agent"]["gmail_poller_online"],
            "outlook_poller_online": payload["agent"]["outlook_poller_online"],
            "meeting_backend": payload["config"].get("meeting_backend"),
            "monitored_mailbox": get_settings().agent_mailbox_email,
        }

    @router.get("/notifications")
    async def employee_notifications(request: Request):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        needs_review = await count_employee_needs_review(
            db,
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
        )
        queue, _ = await list_employee_inbox_history(
            db,
            limit=5,
            skip=0,
            status="needs_review",
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
            review_first=True,
        )
        return {
            "needs_review_count": needs_review,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "latest": [
                {
                    "id": it.get("_id"),
                    "subject": it.get("subject"),
                    "from_display": it.get("from_display"),
                    "created_at": it.get("created_at"),
                }
                for it in queue
            ],
        }

    @router.get("/stats/today")
    async def employee_stats_today(request: Request):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        stats = await employee_daily_stats(
            db,
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
        )
        return stats

    @router.get("/profile")
    async def employee_profile(request: Request):
        user, doc, _supervised, _mailboxes = await _employee_context(request, get_db)
        public = user_to_public(doc)
        public["has_password"] = bool(doc.get("password_hash"))
        return public

    @router.patch("/profile")
    async def employee_profile_update(request: Request, body: ProfileUpdateBody):
        user, _, _, _ = await _employee_context(request, get_db)
        db = get_db(request)
        doc = await update_user_display_name(db, user.id, body.display_name)
        if not doc:
            raise HTTPException(status_code=400, detail="Nom invalide")

        if body.supervised_mailboxes is not None:
            mb_doc = await update_user_supervised_mailboxes(db, user.id, body.supervised_mailboxes)
            if not mb_doc:
                raise HTTPException(status_code=400, detail="Boîtes mail supervisées invalides")
            doc = mb_doc
        elif body.supervised_mailbox is not None:
            mb_doc = await update_user_supervised_mailbox(db, user.id, body.supervised_mailbox)
            if not mb_doc:
                raise HTTPException(status_code=400, detail="Boîte mail supervisée invalide")
            doc = mb_doc

        if body.delegate_email is not None or body.delegate_until is not None:
            until: datetime | None = None
            if body.delegate_until:
                raw = body.delegate_until.strip()
                try:
                    until = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                except ValueError as e:
                    raise HTTPException(status_code=400, detail="Date de délégation invalide") from e
                if until.tzinfo is None:
                    until = until.replace(tzinfo=timezone.utc)
            if body.delegate_email and body.delegate_email.strip() and not until:
                raise HTTPException(status_code=400, detail="delegate_until requis avec delegate_email")
            del_doc = await update_user_delegation(
                db,
                user.id,
                delegate_email=(body.delegate_email or "").strip() or None,
                delegate_until=until if (body.delegate_email or "").strip() else None,
            )
            if not del_doc:
                raise HTTPException(status_code=400, detail="Délégation invalide")
            doc = del_doc

        public = user_to_public(doc)
        public["has_password"] = bool(doc.get("password_hash"))
        return public

    @router.post("/profile/change-password")
    async def employee_change_password(request: Request, body: ChangePasswordBody):
        user, doc, _, _ = await _employee_context(request, get_db)
        if not doc.get("password_hash"):
            raise HTTPException(status_code=400, detail="Compte Microsoft — mot de passe non modifiable ici")
        settings = get_settings()
        min_len = int(getattr(settings, "auth_signup_min_password_length", 8) or 8)
        if len(body.new_password) < min_len:
            raise HTTPException(status_code=400, detail=f"Mot de passe trop court (minimum {min_len} caractères)")
        db = get_db(request)
        err = await change_user_password(
            db,
            user.id,
            current_password=body.current_password,
            new_password=body.new_password,
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        return {"ok": True}

    @router.get("/messages")
    async def employee_messages(
        request: Request,
        limit: int = 30,
        skip: int = 0,
        status: str | None = None,
        q: str | None = None,
        mailbox: str | None = None,
    ):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        lim = max(1, min(limit, 100))
        items, total = await list_employee_inbox_history(
            db,
            limit=lim,
            skip=skip,
            status=status,
            q=q,
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
            mailbox_email=mailbox,
            review_first=True,
        )
        simplified = [
            {
                "id": it.get("_id"),
                "created_at": it.get("created_at"),
                "from_email": it.get("from_email"),
                "from_display": it.get("from_display"),
                "subject": it.get("subject"),
                "status": it.get("status"),
                "action": it.get("action"),
                "reason": it.get("reason"),
                "reply_preview": (it.get("reply_text") or "")[:400],
                "importance_score": it.get("importance_score"),
                "mailbox_email": it.get("mailbox_email"),
            }
            for it in items
        ]
        return {
            "items": simplified,
            "total": total,
            "limit": lim,
            "skip": skip,
            "supervised_mailbox": supervised,
            "supervised_mailboxes": mailboxes,
        }

    @router.get("/messages/{job_id}")
    async def employee_message_detail(request: Request, job_id: str):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        row = await get_employee_job(
            db,
            job_id=job_id,
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
        )
        if not row:
            raise HTTPException(status_code=404, detail="Message introuvable ou accès refusé")
        return {
            "id": row.get("_id"),
            "status": row.get("status"),
            "provider": row.get("provider"),
            "created_at": row.get("created_at"),
            "from_email": row.get("from_email"),
            "from_display": row.get("from_display"),
            "subject": row.get("subject"),
            "message_text": row.get("message_text"),
            "reply_text": row.get("reply_text"),
            "action": row.get("action"),
            "reason": row.get("reason"),
            "importance_score": row.get("importance_score"),
            "mailbox_email": row.get("mailbox_email"),
            "can_intervene": row.get("status") in ("needs_review", "done_draft_only"),
        }

    @router.post("/messages/{job_id}/approve")
    async def employee_message_approve(request: Request, job_id: str, body: HumanRejectBody | None = None):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        settings = get_settings()
        row = await get_employee_job(
            db,
            job_id=job_id,
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
        )
        if not row:
            raise HTTPException(status_code=404, detail="Message introuvable ou accès refusé")
        job = await get_job_by_id(db, job_id=job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Message introuvable")
        reply = _default_reply_text(job)
        if not reply:
            raise HTTPException(
                status_code=400,
                detail="Aucune réponse proposée par l'agent — utilisez « Modifier et envoyer ».",
            )
        note = body.note if body else None
        try:
            result = await send_human_reply(
                settings,
                db,
                job=job,
                reply_text=reply,
                user_email=user.email,
                action="approved",
                note=note,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            log.exception("approve failed")
            raise HTTPException(status_code=502, detail=str(e)) from e
        return {"ok": True, "status": "done_human_sent", "result": result}

    @router.post("/messages/{job_id}/reject")
    async def employee_message_reject(request: Request, job_id: str, body: HumanRejectBody | None = None):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        settings = get_settings()
        job = await get_job_by_id(db, job_id=job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Message introuvable")
        row = await get_employee_job(
            db,
            job_id=job_id,
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
        )
        if not row:
            raise HTTPException(status_code=404, detail="Accès refusé")
        note = body.note if body else None
        reason_code = body.reason_code if body else None
        try:
            result = await reject_human_review(
                settings,
                db,
                job=job,
                user_email=user.email,
                note=note,
                reason_code=reason_code,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {"ok": True, "status": "human_rejected", "result": result}

    @router.post("/messages/{job_id}/edit-send")
    async def employee_message_edit_send(request: Request, job_id: str, body: HumanEditSendBody):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        settings = get_settings()
        job = await get_job_by_id(db, job_id=job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Message introuvable")
        row = await get_employee_job(
            db,
            job_id=job_id,
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
        )
        if not row:
            raise HTTPException(status_code=404, detail="Accès refusé")
        try:
            result = await send_human_reply(
                settings,
                db,
                job=job,
                reply_text=body.reply_text,
                user_email=user.email,
                action="edited_and_sent",
                note=body.note,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            log.exception("edit-send failed")
            raise HTTPException(status_code=502, detail=str(e)) from e
        return {"ok": True, "status": "done_human_sent", "result": result}

    @router.post("/messages/{job_id}/regenerate")
    async def employee_message_regenerate(request: Request, job_id: str):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        settings = get_settings()
        job = await get_job_by_id(db, job_id=job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Message introuvable")
        row = await get_employee_job(
            db,
            job_id=job_id,
            user_id=user.id,
            supervised_mailbox=supervised,
            supervised_mailboxes=mailboxes,
        )
        if not row:
            raise HTTPException(status_code=404, detail="Accès refusé")
        try:
            result = await regenerate_human_reply(settings, db, job=job, user_email=user.email)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            log.exception("regenerate failed")
            raise HTTPException(status_code=502, detail=str(e)) from e
        return {"ok": True, **result}

    @router.post("/messages/batch-approve")
    async def employee_messages_batch_approve(request: Request, body: BatchApproveBody):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        settings = get_settings()
        ok_ids: list[str] = []
        errors: list[dict[str, str]] = []
        for job_id in body.job_ids:
            try:
                row = await get_employee_job(
                    db,
                    job_id=job_id,
                    user_id=user.id,
                    supervised_mailbox=supervised,
                    supervised_mailboxes=mailboxes,
                )
                if not row:
                    errors.append({"id": job_id, "error": "Accès refusé"})
                    continue
                job = await get_job_by_id(db, job_id=job_id)
                if not job:
                    errors.append({"id": job_id, "error": "Introuvable"})
                    continue
                reply = _default_reply_text(job)
                if not reply:
                    errors.append({"id": job_id, "error": "Pas de réponse agent"})
                    continue
                await send_human_reply(
                    settings,
                    db,
                    job=job,
                    reply_text=reply,
                    user_email=user.email,
                    action="batch_approved",
                    note=body.note,
                )
                ok_ids.append(job_id)
            except Exception as e:
                errors.append({"id": job_id, "error": str(e)})
        return {"ok": True, "approved": ok_ids, "errors": errors}

    @router.post("/messages/batch-reject")
    async def employee_messages_batch_reject(request: Request, body: BatchRejectBody):
        user, _, supervised, mailboxes = await _employee_context(request, get_db)
        db = get_db(request)
        settings = get_settings()
        if body.reason_code and body.reason_code not in REJECT_REASON_CODES:
            raise HTTPException(status_code=400, detail="Motif de rejet invalide")
        ok_ids: list[str] = []
        errors: list[dict[str, str]] = []
        for job_id in body.job_ids:
            try:
                row = await get_employee_job(
                    db,
                    job_id=job_id,
                    user_id=user.id,
                    supervised_mailbox=supervised,
                    supervised_mailboxes=mailboxes,
                )
                if not row:
                    errors.append({"id": job_id, "error": "Accès refusé"})
                    continue
                job = await get_job_by_id(db, job_id=job_id)
                if not job:
                    errors.append({"id": job_id, "error": "Introuvable"})
                    continue
                await reject_human_review(
                    settings,
                    db,
                    job=job,
                    user_email=user.email,
                    note=body.note,
                    reason_code=body.reason_code,
                )
                ok_ids.append(job_id)
            except Exception as e:
                errors.append({"id": job_id, "error": str(e)})
        return {"ok": True, "rejected": ok_ids, "errors": errors}

    @router.get("/reject-reasons")
    async def employee_reject_reasons(request: Request):
        await _employee_context(request, get_db)
        labels = {
            "tone": "Ton incorrect",
            "factual": "Erreur factuelle",
            "off_topic": "Hors sujet",
            "legal": "Risque juridique / conformité",
            "incomplete": "Réponse incomplète",
            "other": "Autre",
        }
        return {
            "items": [{"code": c, "label": labels.get(c, c)} for c in REJECT_REASON_CODES],
        }

    @router.post("/meetings/create")
    async def employee_meetings_create(request: Request, body: MeetingCreateBody):
        user, _, _, _ = await _employee_context(request, get_db)
        s = get_settings()
        backend = (getattr(s, "meeting_backend", "google") or "google").strip().lower()
        if backend == "google" and not getattr(s, "tool_calendar_enabled", True):
            raise HTTPException(status_code=503, detail="Calendrier Google désactivé")
        if backend == "microsoft" and not (getattr(s, "graph_client_id", None) or "").strip():
            raise HTTPException(status_code=503, detail="Microsoft Graph non configuré")
        state = get_app_state(request.app)
        try:
            result = await create_meeting_orchestrated(s, body.model_dump())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            log.exception("employee meetings/create failed")
            raise HTTPException(status_code=502, detail=str(e)) from e
        await add_audit_v2(
            state.db,
            job_id=None,
            event_type="meeting_created",
            data={
                "event_id": result.get("event_id"),
                "title": result.get("title"),
                "by_user": user.email,
            },
            actor={"provider": "employee", "conversation_key": user.email},
            trace_id=None,
        )
        return result

    return router
