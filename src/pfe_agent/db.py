from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ASCENDING, ReturnDocument

from .employee_access import employee_can_access_job, employee_scope_mongo_filter


@dataclass
class AgentJob:
    id: str
    job_type: str
    provider_message_id: str
    conversation_key: str
    status: str
    payload: dict[str, Any]
    result: dict[str, Any] | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class MongoDBHandle:
    def __init__(self, client: AsyncIOMotorClient, database_name: str):
        self.client = client
        self.database_name = database_name
        self.db = client[database_name]
        self.jobs = self.db["agent_jobs"]
        self.audit = self.db["audit_log"]
        self.memory = self.db["conversation_memory"]

    async def init_indexes(self) -> None:
        # Idempotence: un provider_message_id ne doit correspondre qu’à un seul job “logique”.
        await self.jobs.create_index([("provider_message_id", ASCENDING)], unique=True, background=True)
        # Pour claim: status + created_at
        await self.jobs.create_index([("status", ASCENDING), ("created_at", ASCENDING)], background=True)
        # Audit queries
        await self.audit.create_index([("ts", ASCENDING)], background=True)
        await self.audit.create_index([("event_type", ASCENDING), ("ts", ASCENDING)], background=True)
        await self.audit.create_index([("job_id", ASCENDING), ("ts", ASCENDING)], background=True)
        await self.audit.create_index([("actor.conversation_key", ASCENDING), ("ts", ASCENDING)], background=True)
        await self.jobs.create_index([("conversation_key", ASCENDING), ("created_at", ASCENDING)], background=True)
        await self.jobs.create_index([("job_type", ASCENDING), ("created_at", ASCENDING)], background=True)
        await self.memory.create_index([("conversation_key", ASCENDING)], unique=True, background=True)
        await self.memory.create_index([("updated_at", ASCENDING)], background=True)
        await self.jobs.create_index([("mailbox_email", ASCENDING), ("created_at", ASCENDING)], background=True)
        await self.jobs.create_index([("assigned_user_id", ASCENDING), ("status", ASCENDING)], background=True)


async def init_db(settings) -> MongoDBHandle:
    """
    Initialise MongoDB et crée les index requis.
    """
    mongodb_url = getattr(settings, "mongodb_url", None)
    if not mongodb_url:
        raise RuntimeError("Missing MONGODB_URL")

    mongodb_db = getattr(settings, "mongodb_db", "pfe")
    client = AsyncIOMotorClient(mongodb_url)
    handle = MongoDBHandle(client=client, database_name=mongodb_db)
    await handle.init_indexes()
    return handle


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _day_bucket_utc(ts: datetime) -> datetime:
    d = ts.astimezone(timezone.utc)
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


async def enqueue_job(
    db: MongoDBHandle,
    *,
    job_type: str,
    provider_message_id: str,
    conversation_key: str,
    payload: dict[str, Any],
    mailbox_email: str | None = None,
    assigned_user_id: str | None = None,
) -> str:
    from .auth.users import find_employee_for_mailbox

    mb = (mailbox_email or "").strip().lower() or None
    assign = (assigned_user_id or "").strip() or None
    if mb and not assign:
        assign = await find_employee_for_mailbox(db, mb)

    existing = await db.jobs.find_one({"provider_message_id": provider_message_id}, projection={"_id": 1, "status": 1})
    if existing:
        if existing.get("status") == "failed":
            upd: dict[str, Any] = {
                "job_type": job_type,
                "conversation_key": conversation_key,
                "payload": payload,
                "status": "queued",
                "result": None,
                "last_error": None,
                "updated_at": _utcnow(),
            }
            if mb:
                upd["mailbox_email"] = mb
            if assign:
                upd["assigned_user_id"] = assign
            await db.jobs.update_one({"_id": existing["_id"]}, {"$set": upd})
        return str(existing["_id"])

    doc: dict[str, Any] = {
        "job_type": job_type,
        "provider_message_id": provider_message_id,
        "conversation_key": conversation_key,
        "status": "queued",
        "payload": payload or {},
        "result": None,
        "last_error": None,
        "created_at": _utcnow(),
        "updated_at": _utcnow(),
    }
    if mb:
        doc["mailbox_email"] = mb
    if assign:
        doc["assigned_user_id"] = assign
    res = await db.jobs.insert_one(doc)
    return str(res.inserted_id)


async def claim_one_job(db: MongoDBHandle) -> AgentJob | None:
    """
    Claim atomique (équivalent SKIP LOCKED):
    - On cherche status=queued
    - On “passe” en running via find_one_and_update
    """
    doc = await db.jobs.find_one_and_update(
        {"status": "queued"},
        {"$set": {"status": "running", "updated_at": _utcnow()}},
        sort=[("created_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if not doc:
        return None

    return AgentJob(
        id=str(doc["_id"]),
        job_type=doc["job_type"],
        provider_message_id=doc["provider_message_id"],
        conversation_key=doc["conversation_key"],
        status=doc["status"],
        payload=doc.get("payload") or {},
        result=doc.get("result"),
        last_error=doc.get("last_error"),
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
    )


async def add_audit(db: MongoDBHandle, *, job_id: str, event_type: str, data: dict[str, Any]) -> None:
    try:
        oid = ObjectId(job_id)
    except Exception:
        oid = None
    doc = {
        "job_id": oid,
        "ts": _utcnow(),
        "event_type": event_type,
        "data": data or {},
    }
    await db.audit.insert_one(doc)


async def add_audit_v2(
    db: MongoDBHandle,
    *,
    job_id: str | None,
    event_type: str,
    data: dict[str, Any] | None = None,
    actor: dict[str, Any] | None = None,
    severity: str | None = None,
    trace_id: str | None = None,
) -> None:
    if job_id:
        try:
            oid = ObjectId(job_id)
        except Exception:
            oid = None
    else:
        oid = None
    doc: dict[str, Any] = {
        "job_id": oid,
        "ts": _utcnow(),
        "event_type": event_type,
        "data": data or {},
    }
    if actor:
        doc["actor"] = actor
    if severity:
        doc["severity"] = severity
    if trace_id:
        doc["trace_id"] = trace_id
    await db.audit.insert_one(doc)


async def update_job_result(
    db: MongoDBHandle,
    *,
    job_id: str,
    status: str,
    result: dict[str, Any] | None = None,
    last_error: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    fields: dict[str, Any] = {
        "status": status,
        "result": result,
        "last_error": last_error,
        "updated_at": _utcnow(),
    }
    if payload is not None:
        fields["payload"] = payload
    await db.jobs.update_one(
        {"_id": ObjectId(job_id)},
        {"$set": fields},
    )


async def count_queued(db: MongoDBHandle) -> int:
    return await db.jobs.count_documents({"status": "queued"})


async def count_jobs_for_conversation_last_minute(db: MongoDBHandle, *, conversation_key: str) -> int:
    since = _utcnow() - timedelta(minutes=1)
    return await db.jobs.count_documents({"conversation_key": conversation_key, "created_at": {"$gte": since}})


async def count_jobs_by_type_last_hour(db: MongoDBHandle, *, job_type: str) -> int:
    since = _utcnow() - timedelta(hours=1)
    return await db.jobs.count_documents({"job_type": job_type, "created_at": {"$gte": since}})


async def list_audit(
    db: MongoDBHandle,
    *,
    limit: int = 200,
    event_type: str | None = None,
    job_id: str | None = None,
    conversation_key: str | None = None,
) -> list[dict[str, Any]]:
    q: dict[str, Any] = {}
    if event_type:
        q["event_type"] = event_type
    if conversation_key:
        q["actor.conversation_key"] = conversation_key
    if job_id:
        try:
            q["job_id"] = ObjectId(job_id)
        except Exception:
            q["job_id"] = None
    cur = db.audit.find(q).sort("ts", -1).limit(max(1, min(limit, 1000)))
    out: list[dict[str, Any]] = []
    async for doc in cur:
        doc["_id"] = str(doc.get("_id"))
        if doc.get("job_id") is not None:
            doc["job_id"] = str(doc["job_id"])
        out.append(doc)
    return out


async def token_usage_by_day(db: MongoDBHandle, *, days: int = 30) -> list[dict[str, Any]]:
    days = max(1, min(days, 365))
    since = _utcnow() - timedelta(days=days)
    pipeline = [
        {"$match": {"event_type": "llm_usage", "ts": {"$gte": since}}},
        {
            "$project": {
                "day": {"$dateTrunc": {"date": "$ts", "unit": "day", "timezone": "UTC"}},
                "prompt_tokens": {"$ifNull": ["$data.prompt_tokens", 0]},
                "completion_tokens": {"$ifNull": ["$data.completion_tokens", 0]},
                "total_tokens": {"$ifNull": ["$data.total_tokens", 0]},
                "conversation_key": "$actor.conversation_key",
                "model": "$data.model",
            }
        },
        {
            "$group": {
                "_id": "$day",
                "prompt_tokens": {"$sum": "$prompt_tokens"},
                "completion_tokens": {"$sum": "$completion_tokens"},
                "total_tokens": {"$sum": "$total_tokens"},
                "events": {"$sum": 1},
            }
        },
        {"$sort": {"_id": 1}},
    ]
    cur = db.audit.aggregate(pipeline)
    out: list[dict[str, Any]] = []
    async for doc in cur:
        out.append(
            {
                "day": doc["_id"].isoformat() if isinstance(doc.get("_id"), datetime) else doc.get("_id"),
                "prompt_tokens": int(doc.get("prompt_tokens") or 0),
                "completion_tokens": int(doc.get("completion_tokens") or 0),
                "total_tokens": int(doc.get("total_tokens") or 0),
                "events": int(doc.get("events") or 0),
            }
        )
    return out


async def security_metrics_by_day(db: MongoDBHandle, *, days: int = 30) -> list[dict[str, Any]]:
    days = max(1, min(days, 365))
    since = _utcnow() - timedelta(days=days)
    pipeline = [
        {"$match": {"event_type": "security_alert", "ts": {"$gte": since}}},
        {
            "$project": {
                "day": {"$dateTrunc": {"date": "$ts", "unit": "day", "timezone": "UTC"}},
                "type": {"$ifNull": ["$data.type", "unknown"]},
                "severity": {"$ifNull": ["$severity", "info"]},
                "blocked": {"$ifNull": ["$data.blocked", False]},
            }
        },
        {
            "$group": {
                "_id": {"day": "$day"},
                "total": {"$sum": 1},
                "content_safety_checked": {"$sum": {"$cond": [{"$eq": ["$type", "content_safety_checked"]}, 1, 0]}},
                "content_safety_blocked": {"$sum": {"$cond": [{"$eq": ["$type", "content_safety_output"]}, 1, 0]}},
                "content_safety_error": {"$sum": {"$cond": [{"$eq": ["$type", "content_safety_error"]}, 1, 0]}},
                "phishing": {"$sum": {"$cond": [{"$regexMatch": {"input": "$type", "regex": "^phishing_" }}, 1, 0]}},
                "phishing_blocked": {"$sum": {"$cond": [{"$and": [{"$regexMatch": {"input": "$type", "regex": "^phishing_"}}, {"$eq": ["$blocked", True]}]}, 1, 0]}},
                "prompt_injection": {"$sum": {"$cond": [{"$eq": ["$type", "prompt_injection"]}, 1, 0]}},
            }
        },
        {"$sort": {"_id.day": 1}},
    ]
    cur = db.audit.aggregate(pipeline)
    out: list[dict[str, Any]] = []
    async for doc in cur:
        day = doc.get("_id", {}).get("day")
        out.append(
            {
                "day": day.isoformat() if isinstance(day, datetime) else str(day),
                "total": int(doc.get("total") or 0),
                "content_safety_checked": int(doc.get("content_safety_checked") or 0),
                "content_safety_blocked": int(doc.get("content_safety_blocked") or 0),
                "content_safety_error": int(doc.get("content_safety_error") or 0),
                "phishing": int(doc.get("phishing") or 0),
                "phishing_blocked": int(doc.get("phishing_blocked") or 0),
                "prompt_injection": int(doc.get("prompt_injection") or 0),
            }
        )
    return out


async def token_usage_by_model(db: MongoDBHandle, *, days: int = 30) -> list[dict[str, Any]]:
    days = max(1, min(days, 365))
    since = _utcnow() - timedelta(days=days)
    pipeline = [
        {"$match": {"event_type": "llm_usage", "ts": {"$gte": since}}},
        {
            "$project": {
                "model": {"$ifNull": ["$data.model", "unknown"]},
                "provider": {"$ifNull": ["$data.provider", "unknown"]},
                "total_tokens": {"$ifNull": ["$data.total_tokens", 0]},
                "prompt_tokens": {"$ifNull": ["$data.prompt_tokens", 0]},
                "completion_tokens": {"$ifNull": ["$data.completion_tokens", 0]},
                "conversation_key": {"$ifNull": ["$actor.conversation_key", ""]},
            }
        },
        {
            "$group": {
                "_id": {"provider": "$provider", "model": "$model"},
                "prompt_tokens": {"$sum": "$prompt_tokens"},
                "completion_tokens": {"$sum": "$completion_tokens"},
                "total_tokens": {"$sum": "$total_tokens"},
                "events": {"$sum": 1},
            }
        },
        {"$sort": {"total_tokens": -1}},
        {"$limit": 50},
    ]
    cur = db.audit.aggregate(pipeline)
    out: list[dict[str, Any]] = []
    async for doc in cur:
        _id = doc.get("_id") or {}
        out.append(
            {
                "provider": _id.get("provider"),
                "model": _id.get("model"),
                "prompt_tokens": int(doc.get("prompt_tokens") or 0),
                "completion_tokens": int(doc.get("completion_tokens") or 0),
                "total_tokens": int(doc.get("total_tokens") or 0),
                "events": int(doc.get("events") or 0),
            }
        )
    return out


async def performance_metrics(db: MongoDBHandle, *, minutes: int = 240) -> dict[str, Any]:
    minutes = max(10, min(minutes, 24 * 60))
    since = _utcnow() - timedelta(minutes=minutes)
    # Pull relevant events only
    cur = db.audit.find({"event_type": {"$in": ["llm_call", "tool_used", "job_finished"]}, "ts": {"$gte": since}})
    llm_ms: list[int] = []
    tool_ms: list[int] = []
    job_ms: list[int] = []
    heatmap: dict[str, dict[str, int]] = {}  # hour -> event_type -> count
    async for doc in cur:
        et = str(doc.get("event_type") or "")
        data = doc.get("data") or {}
        ms = int((data.get("duration_ms") or 0) if isinstance(data, dict) else 0)
        if et == "llm_call" and ms > 0:
            llm_ms.append(ms)
        if et == "tool_used" and ms > 0:
            tool_ms.append(ms)
        if et == "job_finished" and ms > 0:
            job_ms.append(ms)
        ts = doc.get("ts")
        if isinstance(ts, datetime):
            h = ts.astimezone(timezone.utc).strftime("%H")
            heatmap.setdefault(h, {}).setdefault(et, 0)
            heatmap[h][et] += 1

    def pct(values: list[int], p: float) -> int | None:
        if not values:
            return None
        vs = sorted(values)
        k = int(round((len(vs) - 1) * p))
        k = max(0, min(k, len(vs) - 1))
        return int(vs[k])

    return {
        "window_minutes": minutes,
        "llm": {"p50_ms": pct(llm_ms, 0.50), "p95_ms": pct(llm_ms, 0.95), "n": len(llm_ms)},
        "tool": {"p50_ms": pct(tool_ms, 0.50), "p95_ms": pct(tool_ms, 0.95), "n": len(tool_ms)},
        "job": {"p50_ms": pct(job_ms, 0.50), "p95_ms": pct(job_ms, 0.95), "n": len(job_ms)},
        "heatmap_utc": heatmap,
    }


async def total_tokens_for_conversation_today(db: MongoDBHandle, *, conversation_key: str) -> int:
    now = _utcnow()
    start = _day_bucket_utc(now)
    pipeline = [
        {"$match": {"event_type": "llm_usage", "ts": {"$gte": start}, "actor.conversation_key": conversation_key}},
        {"$group": {"_id": None, "total": {"$sum": {"$ifNull": ["$data.total_tokens", 0]}}}},
    ]
    cur = db.audit.aggregate(pipeline)
    docs = [doc async for doc in cur]
    if not docs:
        return 0
    return int(docs[0].get("total") or 0)


async def list_recent_jobs(db: MongoDBHandle, *, limit: int = 50) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 200))
    cur = db.jobs.find({}).sort("created_at", -1).limit(limit)
    out: list[dict[str, Any]] = []
    async for doc in cur:
        doc["_id"] = str(doc.get("_id"))
        out.append(doc)
    return out


async def list_recent_job_traces(db: MongoDBHandle, *, limit: int = 50) -> list[dict[str, Any]]:
    """
    Retourne des jobs récents + événements clés (message_received, llm_call, llm_usage, tool_used, job_finished).
    """
    limit = max(1, min(limit, 100))
    pipeline = [
        {"$sort": {"created_at": -1}},
        {"$limit": limit},
        {
            "$lookup": {
                "from": "audit_log",
                "let": {"jid": "$_id"},
                "pipeline": [
                    {"$match": {"$expr": {"$eq": ["$job_id", "$$jid"]}}},
                    {"$sort": {"ts": 1}},
                    {"$project": {"_id": 0, "ts": 1, "event_type": 1, "data": 1, "severity": 1, "trace_id": 1}},
                ],
                "as": "events",
            }
        },
        {
            "$project": {
                "_id": 1,
                "job_type": 1,
                "provider_message_id": 1,
                "conversation_key": 1,
                "status": 1,
                "payload": 1,
                "result": 1,
                "last_error": 1,
                "created_at": 1,
                "updated_at": 1,
                "events": 1,
            }
        },
    ]
    cur = db.jobs.aggregate(pipeline)
    out: list[dict[str, Any]] = []
    async for doc in cur:
        doc["_id"] = str(doc.get("_id"))
        out.append(doc)
    return out


async def get_job_by_id(db: MongoDBHandle, *, job_id: str) -> dict[str, Any] | None:
    try:
        oid = ObjectId(job_id)
    except Exception:
        return None
    doc = await db.jobs.find_one({"_id": oid})
    if not doc:
        return None
    doc["_id"] = str(doc.get("_id"))
    return doc


async def get_conversation_memory(db: MongoDBHandle, *, conversation_key: str) -> dict[str, Any] | None:
    return await db.memory.find_one({"conversation_key": conversation_key})


def _gmail_history_filter(*, status: str | None, q: str | None) -> dict[str, Any]:
    m: dict[str, Any] = {"job_type": "gmail_incoming"}
    if status and status.strip() and status.strip().lower() != "all":
        parts = [s.strip() for s in status.split(",") if s.strip()]
        if len(parts) == 1:
            m["status"] = parts[0]
        elif parts:
            m["status"] = {"$in": parts}
    qt = (q or "").strip()
    if qt:
        esc = re.escape(qt)
        reg = {"$regex": esc, "$options": "i"}
        m["$or"] = [
            {"payload.gmail.from_email": reg},
            {"payload.gmail.from_header": reg},
            {"payload.gmail.subject": reg},
            {"payload.text": reg},
            {"payload.body": reg},
            {"result.llm_reply.reply_text": reg},
        ]
    return m


def _serialize_gmail_history_row(doc: dict[str, Any]) -> dict[str, Any]:
    payload = doc.get("payload") or {}
    g = payload.get("gmail") if isinstance(payload.get("gmail"), dict) else {}
    if not (g.get("from_email") or g.get("subject") or g.get("from_header")):
        g = _mail_payload(doc)
    result = doc.get("result") if isinstance(doc.get("result"), dict) else {}
    llm_reply = result.get("llm_reply") if isinstance(result.get("llm_reply"), dict) else {}
    reply_text = str(llm_reply.get("reply_text") or result.get("reply_text") or "")
    body = str(payload.get("text") or payload.get("body") or "")
    created = doc.get("created_at")
    updated = doc.get("updated_at")
    from_email = str(g.get("from_email") or "").strip()
    from_display = str(g.get("from_header") or from_email or "").strip()
    subject = str(g.get("subject") or "").strip()
    return {
        "_id": str(doc.get("_id")),
        "status": doc.get("status"),
        "created_at": created.isoformat() if isinstance(created, datetime) else None,
        "updated_at": updated.isoformat() if isinstance(updated, datetime) else None,
        "from_email": from_email,
        "from_display": from_display or from_email or "Expéditeur inconnu",
        "subject": subject or "(sans objet)",
        "message_text": body[:8000],
        "reply_text": reply_text[:8000],
        "action": str(result.get("action") or ""),
        "reason": str(result.get("reason") or ""),
        "conversation_key": str(doc.get("conversation_key") or ""),
        "provider_message_id": str(doc.get("provider_message_id") or ""),
        "importance_score": result.get("importance_score"),
    }


async def list_gmail_inbox_history(
    db: MongoDBHandle,
    *,
    limit: int = 50,
    skip: int = 0,
    status: str | None = None,
    q: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    limit = max(1, min(limit, 200))
    skip = max(0, min(skip, 10_000))
    filt = _gmail_history_filter(status=status, q=q)
    total = await db.jobs.count_documents(filt)
    cur = db.jobs.find(filt).sort("created_at", -1).skip(skip).limit(limit)
    rows: list[dict[str, Any]] = []
    async for doc in cur:
        rows.append(_serialize_gmail_history_row(doc))
    return rows, int(total)


EMPLOYEE_INBOX_JOB_TYPES = ("gmail_incoming", "outlook_incoming")
EMPLOYEE_VISIBLE_STATUSES = (
    "done_sent",
    "done_draft_only",
    "done_fallback_ack",
    "done_human_sent",
    "needs_review",
    "human_rejected",
)


def _mail_payload(doc: dict[str, Any]) -> dict[str, Any]:
    payload = doc.get("payload") or {}
    g = payload.get("gmail") if isinstance(payload.get("gmail"), dict) else {}
    if g.get("from_email") or g.get("subject") or g.get("from_header"):
        return g
    o = payload.get("outlook") if isinstance(payload.get("outlook"), dict) else {}
    if o.get("from_email") or o.get("subject") or o.get("from_header"):
        return o
    # Fallback: parser le corps stocké ("EMAIL RECEIVED\nFrom:...\nSubject:...")
    body = str(payload.get("text") or payload.get("body") or "")
    from_email = ""
    subject = ""
    m_from = re.search(r"(?im)^\s*From:\s*(.+)\s*$", body)
    m_subj = re.search(r"(?im)^\s*Subject:\s*(.+)\s*$", body)
    if m_from:
        from_email = m_from.group(1).strip()
    if m_subj:
        subject = m_subj.group(1).strip()
    return {"from_email": from_email, "from_header": from_email, "subject": subject}


def _employee_scope_filter(
    *,
    user_id: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
) -> dict[str, Any]:
    return employee_scope_mongo_filter(
        user_id=user_id,
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
    )


def _employee_inbox_filter(
    *,
    status: str | None,
    q: str | None,
    user_id: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
    mailbox_email: str | None = None,
) -> dict[str, Any]:
    visible = set(EMPLOYEE_VISIBLE_STATUSES)
    m: dict[str, Any] = {
        "job_type": {"$in": list(EMPLOYEE_INBOX_JOB_TYPES)},
        "status": {"$in": list(EMPLOYEE_VISIBLE_STATUSES)},
    }
    scope = _employee_scope_filter(
        user_id=user_id,
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
    )
    if "$or" in scope:
        m["$and"] = [scope]
    else:
        m.update(scope)
    if status and status.strip() and status.strip().lower() != "all":
        parts = [s.strip() for s in status.split(",") if s.strip() and s.strip() in visible]
        if len(parts) == 1:
            m["status"] = parts[0]
        elif parts:
            m["status"] = {"$in": parts}
    mb_filter = (mailbox_email or "").strip().lower()
    if mb_filter:
        mb_clause = {"mailbox_email": mb_filter}
        if "$and" in m:
            m["$and"].append(mb_clause)
        else:
            m["$and"] = [mb_clause]
    qt = (q or "").strip()
    if qt:
        esc = re.escape(qt)
        reg = {"$regex": esc, "$options": "i"}
        search_or = [
            {"payload.gmail.from_email": reg},
            {"payload.gmail.from_header": reg},
            {"payload.gmail.subject": reg},
            {"payload.outlook.from_email": reg},
            {"payload.outlook.from_header": reg},
            {"payload.outlook.subject": reg},
            {"payload.text": reg},
            {"payload.body": reg},
            {"result.llm_reply.reply_text": reg},
        ]
        if "$and" in m:
            m["$and"].append({"$or": search_or})
        else:
            m["$or"] = search_or
    return m


def _serialize_inbox_history_row(doc: dict[str, Any]) -> dict[str, Any]:
    payload = doc.get("payload") or {}
    mail = _mail_payload(doc)
    result = doc.get("result") if isinstance(doc.get("result"), dict) else {}
    llm_reply = result.get("llm_reply") if isinstance(result.get("llm_reply"), dict) else {}
    reply_text = str(llm_reply.get("reply_text") or result.get("reply_text") or "")
    body = str(payload.get("text") or payload.get("body") or "")
    created = doc.get("created_at")
    updated = doc.get("updated_at")
    job_type = str(doc.get("job_type") or "")
    importance = result.get("importance_score")
    from_email = str(mail.get("from_email") or "").strip()
    from_display = str(mail.get("from_header") or from_email or "").strip()
    subject = str(mail.get("subject") or "").strip()
    return {
        "_id": str(doc.get("_id")),
        "status": doc.get("status"),
        "job_type": job_type,
        "provider": "outlook" if job_type == "outlook_incoming" else "gmail",
        "created_at": created.isoformat() if isinstance(created, datetime) else None,
        "updated_at": updated.isoformat() if isinstance(updated, datetime) else None,
        "from_email": from_email,
        "from_display": from_display or from_email or "Expéditeur inconnu",
        "subject": subject or "(sans objet)",
        "message_text": body[:8000],
        "reply_text": reply_text[:8000],
        "action": str(result.get("action") or ""),
        "reason": str(result.get("reason") or ""),
        "conversation_key": str(doc.get("conversation_key") or ""),
        "provider_message_id": str(doc.get("provider_message_id") or ""),
        "mailbox_email": str(doc.get("mailbox_email") or ""),
        "assigned_user_id": str(doc.get("assigned_user_id") or ""),
        "importance_score": importance,
        "human_note": str(result.get("note") or ""),
    }


async def list_employee_inbox_history(
    db: MongoDBHandle,
    *,
    limit: int = 50,
    skip: int = 0,
    status: str | None = None,
    q: str | None = None,
    user_id: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
    mailbox_email: str | None = None,
    review_first: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    limit = max(1, min(limit, 200))
    skip = max(0, min(skip, 10_000))
    filt = _employee_inbox_filter(
        status=status,
        q=q,
        user_id=user_id,
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
        mailbox_email=mailbox_email,
    )
    total = await db.jobs.count_documents(filt)
    if review_first:
        pipeline: list[dict[str, Any]] = [
            {"$match": filt},
            {
                "$addFields": {
                    "_review_prio": {
                        "$switch": {
                            "branches": [
                                {"case": {"$eq": ["$status", "needs_review"]}, "then": 0},
                                {"case": {"$eq": ["$status", "done_draft_only"]}, "then": 1},
                            ],
                            "default": 2,
                        }
                    }
                }
            },
            {"$sort": {"_review_prio": 1, "created_at": -1}},
            {"$skip": skip},
            {"$limit": limit},
        ]
        rows: list[dict[str, Any]] = []
        async for doc in db.jobs.aggregate(pipeline):
            rows.append(_serialize_inbox_history_row(doc))
        return rows, int(total)
    cur = db.jobs.find(filt).sort("created_at", -1).skip(skip).limit(limit)
    rows = []
    async for doc in cur:
        rows.append(_serialize_inbox_history_row(doc))
    return rows, int(total)


async def count_employee_needs_review(
    db: MongoDBHandle,
    *,
    user_id: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
) -> int:
    filt = _employee_inbox_filter(
        status="needs_review",
        q=None,
        user_id=user_id,
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
    )
    filt["status"] = "needs_review"
    return int(await db.jobs.count_documents(filt))


async def count_employee_status(
    db: MongoDBHandle,
    *,
    user_id: str,
    status: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
    since: datetime | None = None,
) -> int:
    filt = _employee_inbox_filter(
        status=status,
        q=None,
        user_id=user_id,
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
    )
    if since is not None:
        filt = {**filt, "updated_at": {"$gte": since}}
    return int(await db.jobs.count_documents(filt))


async def employee_daily_stats(
    db: MongoDBHandle,
    *,
    user_id: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
) -> dict[str, Any]:
    start = _day_bucket_utc(_utcnow())
    base_kwargs = dict(
        user_id=user_id,
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
    )
    needs_review = await count_employee_needs_review(db, **base_kwargs)
    drafts = await count_employee_status(db, status="done_draft_only", **base_kwargs)
    sent_today = await count_employee_status(db, status="done_human_sent", since=start, **base_kwargs)
    rejected_today = await count_employee_status(db, status="human_rejected", since=start, **base_kwargs)
    # Also count auto-sent today in employee scope
    auto_sent_today = await count_employee_status(db, status="done_sent", since=start, **base_kwargs)
    queue, _ = await list_employee_inbox_history(
        db,
        limit=5,
        skip=0,
        status="needs_review",
        user_id=user_id,
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
        review_first=True,
    )
    return {
        "day_utc": start.isoformat(),
        "needs_review": needs_review,
        "drafts": drafts,
        "sent_today": sent_today + auto_sent_today,
        "human_sent_today": sent_today,
        "rejected_today": rejected_today,
        "queue": queue,
    }


async def get_employee_job(
    db: MongoDBHandle,
    *,
    job_id: str,
    user_id: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
) -> dict[str, Any] | None:
    doc = await get_job_by_id(db, job_id=job_id)
    if not doc:
        return None
    if doc.get("job_type") not in EMPLOYEE_INBOX_JOB_TYPES:
        return None
    if doc.get("status") not in EMPLOYEE_VISIBLE_STATUSES:
        return None
    if not employee_can_access_job(
        doc,
        user_id=user_id,
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
    ):
        return None
    return _serialize_inbox_history_row(doc)


async def gmail_inbound_summary_today_utc(db: MongoDBHandle) -> dict[str, Any]:
    start = _day_bucket_utc(_utcnow())
    base = {"job_type": "gmail_incoming", "created_at": {"$gte": start}}
    received = await db.jobs.count_documents(base)
    processed = await db.jobs.count_documents({**base, "status": {"$nin": ["queued", "running"]}})
    with_agent_reply = await db.jobs.count_documents(
        {**base, "status": {"$in": ["done_sent", "done_draft_only", "done_fallback_ack"]}}
    )
    return {
        "day_utc": start.isoformat(),
        "received": received,
        "processed": processed,
        "with_agent_reply": with_agent_reply,
    }


async def gmail_inbound_volume_by_day(db: MongoDBHandle, *, days: int = 14) -> list[dict[str, Any]]:
    days = max(1, min(days, 90))
    since = _utcnow() - timedelta(days=days)
    pipeline = [
        {"$match": {"job_type": "gmail_incoming", "created_at": {"$gte": since}}},
        {
            "$project": {
                "day": {"$dateTrunc": {"date": "$created_at", "unit": "day", "timezone": "UTC"}},
                "status": 1,
            }
        },
        {
            "$group": {
                "_id": "$day",
                "received": {"$sum": 1},
                "with_reply": {
                    "$sum": {
                        "$cond": [
                            {"$in": ["$status", ["done_sent", "done_draft_only", "done_fallback_ack"]]},
                            1,
                            0,
                        ]
                    }
                },
                "needs_review": {"$sum": {"$cond": [{"$eq": ["$status", "needs_review"]}, 1, 0]}},
                "skipped": {"$sum": {"$cond": [{"$eq": ["$status", "skipped"]}, 1, 0]}},
                "failed": {"$sum": {"$cond": [{"$eq": ["$status", "failed"]}, 1, 0]}},
            }
        },
        {"$sort": {"_id": 1}},
    ]
    cur = db.jobs.aggregate(pipeline)
    out: list[dict[str, Any]] = []
    async for doc in cur:
        day = doc.get("_id")
        out.append(
            {
                "day": day.isoformat() if isinstance(day, datetime) else str(day),
                "received": int(doc.get("received") or 0),
                "with_reply": int(doc.get("with_reply") or 0),
                "needs_review": int(doc.get("needs_review") or 0),
                "skipped": int(doc.get("skipped") or 0),
                "failed": int(doc.get("failed") or 0),
            }
        )
    return out


async def upsert_conversation_memory(
    db: MongoDBHandle,
    *,
    conversation_key: str,
    thread_id: str | None,
    summary: str,
    action_items: list[str],
    last_message_id: str | None,
) -> None:
    now = _utcnow()
    await db.memory.update_one(
        {"conversation_key": conversation_key},
        {
            "$set": {
                "conversation_key": conversation_key,
                "thread_id": thread_id,
                "summary": summary,
                "action_items": action_items,
                "last_message_id": last_message_id,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )

