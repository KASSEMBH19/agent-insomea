import asyncio
import logging

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from .agent_status import build_agent_status
from .auth.deps import require_admin, require_employee_or_admin
from .auth.users import ensure_seed_admin_user, ensure_user_indexes, seed_default_users
from .db import (
    add_audit_v2,
    count_queued,
    enqueue_job,
    get_job_by_id,
    gmail_inbound_summary_today_utc,
    gmail_inbound_volume_by_day,
    init_db,
    list_gmail_inbox_history,
    list_recent_job_traces,
    list_audit,
    security_metrics_by_day,
    token_usage_by_model,
    token_usage_by_day,
    performance_metrics,
)
from .settings import Settings, get_settings
from .worker import worker_loop
from .tools.gmail import gmail_poll_loop
from .tools.outlook_mail import outlook_poll_loop
from .runtime_flags import get_safe_mode_gmail, set_safe_mode_gmail
from .meeting_orchestrator import create_meeting_orchestrated
from .routers.auth_routes import create_auth_router
from .routers.employee_routes import create_employee_router

log = logging.getLogger("pfe_agent.gateway")


class MeetingCreateBody(BaseModel):
    objective: str = Field(..., min_length=5)
    duration_minutes: int = Field(60, ge=15, le=480)
    attendees: list[str] = Field(default_factory=list)
    timezone: str = Field("Europe/Paris")
    preferred_start: str | None = Field(None, description="ISO local YYYY-MM-DDTHH:MM ou avec secondes")
    preferred_date: str | None = Field(None, description="YYYY-MM-DD")
    create_google_meet: bool = True


def _task_done_callback(task: asyncio.Task) -> None:
    try:
        exc = task.exception()
    except asyncio.CancelledError:
        return
    if exc is not None:
        log.error("Tâche background %s terminée en erreur", task.get_name(), exc_info=exc)


def _get_app_state(app: FastAPI):
    if not hasattr(app.state, "db"):
        raise RuntimeError("App not initialized yet (db missing)")
    return app.state


def _get_db(request: Request):
    return _get_app_state(request.app).db


def create_app() -> FastAPI:
    settings = get_settings()
    if not settings.mongodb_url:
        raise RuntimeError("Missing MONGODB_URL")

    app = FastAPI(title="PFE Agent Gateway", version="0.2.0")

    # Origines explicites uniquement (allow_origin_regex provoque une erreur 500 sur OPTIONS
    # avec les routers inclus : AttributeError '_IncludedRouter' has no attribute 'path').
    cors_origins = list(
        dict.fromkeys(
            [
                "http://localhost:3000",
                "http://127.0.0.1:3000",
                *(settings.cors_allow_origins or []),
            ]
        )
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[],
        max_age=600,
    )

    app.include_router(create_auth_router(get_db=_get_db))
    app.include_router(create_employee_router(get_db=_get_db, get_app_state=_get_app_state))

    @app.on_event("startup")
    async def startup_event():
        db = await init_db(settings)
        await ensure_user_indexes(db)
        await seed_default_users(db, settings)
        await ensure_seed_admin_user(db, settings)
        app.state.db = db
        wt = asyncio.create_task(worker_loop(settings=settings, db=db), name="agent_worker")
        wt.add_done_callback(_task_done_callback)
        app.state.worker_task = wt
        if settings.gmail_poll_enabled and settings.tool_gmail_enabled:
            gt = asyncio.create_task(gmail_poll_loop(settings=settings, db=db), name="gmail_poller")
            gt.add_done_callback(_task_done_callback)
            app.state.gmail_task = gt
        else:
            log.info("Gmail poller désactivé (GMAIL_POLL_ENABLED=false ou TOOL_GMAIL_ENABLED=false)")
            app.state.gmail_task = None
        if settings.outlook_poll_enabled and settings.tool_outlook_enabled:
            ot = asyncio.create_task(outlook_poll_loop(settings=settings, db=db), name="outlook_poller")
            ot.add_done_callback(_task_done_callback)
            app.state.outlook_task = ot
        else:
            log.info("Outlook poller désactivé (OUTLOOK_POLL_ENABLED=false ou TOOL_OUTLOOK_ENABLED=false)")
            app.state.outlook_task = None
        log.info("Gateway prêt (auth JWT + espaces employee/admin)")

    @app.get("/")
    async def root():
        return {
            "service": "pfe-agent",
            "health": "/health",
            "auth": "/auth/login",
            "employee": "/employee/*",
            "admin": "/admin/*",
        }

    @app.get("/health", response_class=PlainTextResponse)
    async def health():
        state = _get_app_state(app)
        queued = await count_queued(state.db)
        return f"ok (queued_jobs={queued})"

    # --------------------
    # Admin / AIOps API (JWT admin ou X-Admin-Api-Key legacy)
    # --------------------
    @app.get("/admin/agent/status")
    async def admin_agent_status(request: Request):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        return await build_agent_status(state, get_settings())

    @app.post("/meetings/create")
    async def meetings_create(request: Request, body: MeetingCreateBody):
        """Legacy: admin API key ou JWT admin/employee."""
        await require_employee_or_admin(request, _get_db(request))
        s = get_settings()
        backend = (getattr(s, "meeting_backend", "google") or "google").strip().lower()
        if backend == "google" and not getattr(s, "tool_calendar_enabled", True):
            raise HTTPException(status_code=503, detail="TOOL_CALENDAR_ENABLED=false")
        if backend == "microsoft" and not (getattr(s, "graph_client_id", None) or "").strip():
            raise HTTPException(status_code=503, detail="MEETING_BACKEND=microsoft requires GRAPH_CLIENT_ID")
        state = _get_app_state(request.app)
        try:
            result = await create_meeting_orchestrated(s, body.model_dump())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            log.exception("meetings/create failed")
            raise HTTPException(status_code=502, detail=str(e)) from e
        await add_audit_v2(
            state.db,
            job_id=None,
            event_type="meeting_created",
            data={
                "event_id": result.get("event_id"),
                "title": result.get("title"),
                "calendar_id": result.get("calendar_id"),
                "hangout_link": result.get("hangout_link"),
            },
            actor={"provider": "admin", "conversation_key": "meetings"},
            trace_id=None,
        )
        return result

    @app.post("/admin/agent/safe-mode/gmail")
    async def admin_set_safe_mode_gmail(request: Request):
        await require_admin(request, _get_db(request))
        try:
            body = await request.json()
        except Exception:
            body = {}
        enabled = bool(body.get("enabled", False)) if isinstance(body, dict) else False
        set_safe_mode_gmail(enabled)
        return {"ok": True, "safe_mode_gmail": bool(get_safe_mode_gmail())}

    @app.get("/admin/observability/audit")
    async def admin_audit(request: Request, limit: int = 200, event_type: str | None = None, job_id: str | None = None, conversation_key: str | None = None):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        return {"items": await list_audit(state.db, limit=limit, event_type=event_type, job_id=job_id, conversation_key=conversation_key)}

    @app.get("/admin/observability/traces")
    async def admin_traces(request: Request, limit: int = 50):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        return {"items": await list_recent_job_traces(state.db, limit=limit)}

    @app.get("/admin/observability/document-intelligence")
    async def admin_document_intelligence_events(request: Request, limit: int = 100):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        lim = max(1, min(limit, 500))
        return {"items": await list_audit(state.db, limit=lim, event_type="document_intelligence_used")}

    @app.get("/admin/metrics/tokens")
    async def admin_tokens(request: Request, days: int = 30):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        series = await token_usage_by_day(state.db, days=days)
        return {"days": days, "series": series}

    @app.get("/admin/metrics/security")
    async def admin_security_metrics(request: Request, days: int = 30):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        series = await security_metrics_by_day(state.db, days=days)
        return {"days": days, "series": series}

    @app.get("/admin/metrics/costs")
    async def admin_costs(request: Request, days: int = 30):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        by_model = await token_usage_by_model(state.db, days=days)
        return {"days": days, "by_model": by_model}

    @app.get("/admin/metrics/performance")
    async def admin_performance(request: Request, minutes: int = 240):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        return await performance_metrics(state.db, minutes=minutes)

    @app.get("/admin/gmail/history")
    async def admin_gmail_history(
        request: Request,
        limit: int = 50,
        skip: int = 0,
        status: str | None = None,
        q: str | None = None,
    ):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        items, total = await list_gmail_inbox_history(state.db, limit=limit, skip=skip, status=status, q=q)
        return {"items": items, "total": total, "limit": limit, "skip": skip}

    @app.get("/admin/metrics/gmail-volume")
    async def admin_gmail_volume(request: Request, days: int = 14):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        series = await gmail_inbound_volume_by_day(state.db, days=days)
        today = await gmail_inbound_summary_today_utc(state.db)
        return {"days": days, "series": series, "today_utc": today}

    @app.get("/admin/security/alerts")
    async def admin_security_alerts(request: Request, limit: int = 200):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        items = await list_audit(state.db, limit=limit, event_type="security_alert")
        return {"items": items}

    @app.post("/admin/jobs/replay")
    async def admin_jobs_replay(request: Request, job_id: str):
        await require_admin(request, _get_db(request))
        state = _get_app_state(request.app)
        src = await get_job_by_id(state.db, job_id=job_id)
        if not src:
            raise HTTPException(status_code=404, detail="Job not found")
        replay_key = f"replay:{job_id}:{asyncio.get_event_loop().time():.6f}"
        new_id = await enqueue_job(
            state.db,
            job_type=str(src.get("job_type") or "unknown"),
            provider_message_id=replay_key,
            conversation_key=str(src.get("conversation_key") or replay_key),
            payload=dict(src.get("payload") or {}),
        )
        await add_audit_v2(
            state.db,
            job_id=new_id,
            event_type="replay_enqueued",
            data={"source_job_id": job_id, "provider_message_id": replay_key},
            actor={"provider": "admin", "conversation_key": str(src.get("conversation_key") or "")},
            trace_id=None,
        )
        return {"ok": True, "job_id": new_id, "source_job_id": job_id}

    return app
