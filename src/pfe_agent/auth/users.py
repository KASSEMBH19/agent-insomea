from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument

from ..db import MongoDBHandle
from .jwt_utils import ROLE_ADMIN, ROLE_EMPLOYEE, VALID_ROLES
from .passwords import hash_password, verify_password


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _users(db: MongoDBHandle):
    return db.db["users"]


def _mailboxes_from_doc(doc: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for raw in doc.get("supervised_mailboxes") or []:
        mb = (raw or "").strip().lower()
        if mb and "@" in mb and mb not in out:
            out.append(mb)
    single = (doc.get("supervised_mailbox") or "").strip().lower()
    if single and "@" in single and single not in out:
        out.insert(0, single)
    return out


def user_to_public(doc: dict[str, Any]) -> dict[str, Any]:
    mailboxes = _mailboxes_from_doc(doc)
    return {
        "id": str(doc.get("_id")),
        "email": doc.get("email"),
        "role": doc.get("role"),
        "display_name": doc.get("display_name") or doc.get("email"),
        "supervised_mailbox": mailboxes[0] if mailboxes else doc.get("supervised_mailbox"),
        "supervised_mailboxes": mailboxes,
        "delegate_email": doc.get("delegate_email"),
        "delegate_until": doc.get("delegate_until").isoformat()
        if isinstance(doc.get("delegate_until"), datetime)
        else doc.get("delegate_until"),
    }


async def ensure_user_indexes(db: MongoDBHandle) -> None:
    await _users(db).create_index([("email", 1)], unique=True, background=True)
    await _users(db).create_index([("microsoft_oid", 1)], sparse=True, background=True)


async def find_user_by_email(db: MongoDBHandle, email: str) -> dict[str, Any] | None:
    return await _users(db).find_one({"email": (email or "").strip().lower()})


async def find_user_by_id(db: MongoDBHandle, user_id: str) -> dict[str, Any] | None:
    try:
        oid = ObjectId(user_id)
    except Exception:
        return None
    return await _users(db).find_one({"_id": oid})


async def find_user_by_microsoft_oid(db: MongoDBHandle, oid: str) -> dict[str, Any] | None:
    if not oid:
        return None
    return await _users(db).find_one({"microsoft_oid": oid})


async def create_user(
    db: MongoDBHandle,
    *,
    email: str,
    password: str | None,
    role: str,
    display_name: str | None = None,
    microsoft_oid: str | None = None,
) -> dict[str, Any]:
    email_norm = (email or "").strip().lower()
    role_norm = (role or ROLE_EMPLOYEE).strip().lower()
    if role_norm not in VALID_ROLES:
        role_norm = ROLE_EMPLOYEE
    doc: dict[str, Any] = {
        "email": email_norm,
        "role": role_norm,
        "display_name": (display_name or email_norm).strip(),
        "created_at": _utcnow(),
        "updated_at": _utcnow(),
    }
    if password:
        doc["password_hash"] = hash_password(password)
    if microsoft_oid:
        doc["microsoft_oid"] = microsoft_oid
    res = await _users(db).insert_one(doc)
    doc["_id"] = res.inserted_id
    return doc


async def upsert_microsoft_user(
    db: MongoDBHandle,
    *,
    email: str,
    display_name: str,
    microsoft_oid: str,
    default_role: str = ROLE_EMPLOYEE,
) -> dict[str, Any]:
    existing = await find_user_by_microsoft_oid(db, microsoft_oid)
    if existing:
        await _users(db).update_one(
            {"_id": existing["_id"]},
            {"$set": {"display_name": display_name, "email": email.strip().lower(), "updated_at": _utcnow()}},
        )
        existing["display_name"] = display_name
        existing["email"] = email.strip().lower()
        return existing

    by_email = await find_user_by_email(db, email)
    if by_email:
        await _users(db).update_one(
            {"_id": by_email["_id"]},
            {"$set": {"microsoft_oid": microsoft_oid, "display_name": display_name, "updated_at": _utcnow()}},
        )
        by_email["microsoft_oid"] = microsoft_oid
        by_email["display_name"] = display_name
        return by_email

    return await create_user(
        db,
        email=email,
        password=None,
        role=default_role,
        display_name=display_name,
        microsoft_oid=microsoft_oid,
    )


async def find_employee_for_mailbox(db: MongoDBHandle, mailbox_email: str) -> str | None:
    """Retourne l'id du premier employé supervisant cette boîte mail."""
    mailbox = (mailbox_email or "").strip().lower()
    if not mailbox:
        return None
    doc = await _users(db).find_one(
        {
            "role": ROLE_EMPLOYEE,
            "$or": [
                {"supervised_mailbox": mailbox},
                {"supervised_mailboxes": mailbox},
            ],
        },
        sort=[("created_at", 1)],
    )
    return str(doc["_id"]) if doc else None


def _normalize_mailbox_list(mailboxes: list[str] | None, fallback: str | None = None) -> list[str]:
    out: list[str] = []
    for raw in mailboxes or []:
        mb = (raw or "").strip().lower()
        if mb and "@" in mb and mb not in out:
            out.append(mb)
    fb = (fallback or "").strip().lower()
    if fb and "@" in fb and fb not in out:
        out.insert(0, fb)
    return out


async def update_user_supervised_mailbox(db: MongoDBHandle, user_id: str, mailbox: str) -> dict[str, Any] | None:
    mb = (mailbox or "").strip().lower()
    if not mb or "@" not in mb:
        return None
    try:
        oid = ObjectId(user_id)
    except Exception:
        return None
    existing = await find_user_by_id(db, user_id)
    mailboxes = _normalize_mailbox_list(
        list(existing.get("supervised_mailboxes") or []) if existing else [],
        fallback=mb,
    )
    if mb not in mailboxes:
        mailboxes.insert(0, mb)
    doc = await _users(db).find_one_and_update(
        {"_id": oid, "role": ROLE_EMPLOYEE},
        {
            "$set": {
                "supervised_mailbox": mailboxes[0],
                "supervised_mailboxes": mailboxes,
                "updated_at": _utcnow(),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    return doc


async def update_user_supervised_mailboxes(
    db: MongoDBHandle,
    user_id: str,
    mailboxes: list[str],
) -> dict[str, Any] | None:
    cleaned = _normalize_mailbox_list(mailboxes)
    if not cleaned:
        return None
    try:
        oid = ObjectId(user_id)
    except Exception:
        return None
    doc = await _users(db).find_one_and_update(
        {"_id": oid, "role": ROLE_EMPLOYEE},
        {
            "$set": {
                "supervised_mailbox": cleaned[0],
                "supervised_mailboxes": cleaned,
                "updated_at": _utcnow(),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    return doc


async def update_user_delegation(
    db: MongoDBHandle,
    user_id: str,
    *,
    delegate_email: str | None,
    delegate_until: datetime | None,
) -> dict[str, Any] | None:
    try:
        oid = ObjectId(user_id)
    except Exception:
        return None
    email = (delegate_email or "").strip().lower() or None
    if email and "@" not in email:
        return None
    fields: dict[str, Any] = {"updated_at": _utcnow()}
    if email and delegate_until:
        fields["delegate_email"] = email
        fields["delegate_until"] = delegate_until
    else:
        fields["delegate_email"] = None
        fields["delegate_until"] = None
    doc = await _users(db).find_one_and_update(
        {"_id": oid, "role": ROLE_EMPLOYEE},
        {"$set": fields},
        return_document=ReturnDocument.AFTER,
    )
    return doc


async def collect_effective_mailboxes(db: MongoDBHandle, user_doc: dict[str, Any]) -> list[str]:
    """Boîtes de l'employé + boîtes déléguées temporairement vers lui."""
    mailboxes = _mailboxes_from_doc(user_doc)
    my_email = (user_doc.get("email") or "").strip().lower()
    if not my_email:
        return mailboxes
    now = _utcnow()
    async for donor in _users(db).find(
        {
            "role": ROLE_EMPLOYEE,
            "delegate_email": my_email,
            "delegate_until": {"$gte": now},
        }
    ):
        for mb in _mailboxes_from_doc(donor):
            if mb not in mailboxes:
                mailboxes.append(mb)
    return mailboxes


async def update_user_display_name(db: MongoDBHandle, user_id: str, display_name: str) -> dict[str, Any] | None:
    name = (display_name or "").strip()
    if not name:
        return None
    try:
        oid = ObjectId(user_id)
    except Exception:
        return None
    doc = await _users(db).find_one_and_update(
        {"_id": oid},
        {"$set": {"display_name": name, "updated_at": _utcnow()}},
        return_document=ReturnDocument.AFTER,
    )
    return doc


async def change_user_password(
    db: MongoDBHandle,
    user_id: str,
    *,
    current_password: str,
    new_password: str,
) -> str | None:
    """Retourne un message d'erreur, ou None si succès."""
    doc = await find_user_by_id(db, user_id)
    if not doc:
        return "Utilisateur introuvable"
    if not doc.get("password_hash"):
        return "Ce compte utilise la connexion Microsoft — le mot de passe ne peut pas être modifié ici"
    if not verify_password(current_password, str(doc["password_hash"])):
        return "Mot de passe actuel incorrect"
    if not (new_password or "").strip():
        return "Nouveau mot de passe requis"
    try:
        oid = ObjectId(user_id)
    except Exception:
        return "Utilisateur introuvable"
    await _users(db).update_one(
        {"_id": oid},
        {"$set": {"password_hash": hash_password(new_password), "updated_at": _utcnow()}},
    )
    return None


async def set_user_role(db: MongoDBHandle, user_id: str, role: str) -> None:
    role_norm = (role or ROLE_EMPLOYEE).strip().lower()
    if role_norm not in VALID_ROLES:
        role_norm = ROLE_EMPLOYEE
    try:
        oid = ObjectId(user_id)
    except Exception:
        return
    await _users(db).update_one({"_id": oid}, {"$set": {"role": role_norm, "updated_at": _utcnow()}})


async def ensure_seed_admin_user(db: MongoDBHandle, settings: Any) -> None:
    """Garantit que le compte admin seed existe toujours (mot de passe depuis .env)."""
    admin_email = (getattr(settings, "auth_seed_admin_email", None) or "").strip().lower()
    admin_password = getattr(settings, "auth_seed_admin_password", None) or ""
    if not admin_email or not admin_password:
        return

    existing = await find_user_by_email(db, admin_email)
    if existing:
        await _users(db).update_one(
            {"_id": existing["_id"]},
            {
                "$set": {
                    "role": ROLE_ADMIN,
                    "password_hash": hash_password(admin_password),
                    "display_name": existing.get("display_name") or "Administrateur",
                    "updated_at": _utcnow(),
                }
            },
        )
        return

    await create_user(
        db,
        email=admin_email,
        password=admin_password,
        role=ROLE_ADMIN,
        display_name="Administrateur",
    )


async def seed_default_users(db: MongoDBHandle, settings: Any) -> None:
    count = await _users(db).count_documents({})
    if count > 0:
        return

    admin_email = (getattr(settings, "auth_seed_admin_email", None) or "").strip().lower()
    admin_password = getattr(settings, "auth_seed_admin_password", None) or ""
    employee_email = (getattr(settings, "auth_seed_employee_email", None) or "").strip().lower()
    employee_password = getattr(settings, "auth_seed_employee_password", None) or ""

    if admin_email and admin_password:
        await create_user(
            db,
            email=admin_email,
            password=admin_password,
            role=ROLE_ADMIN,
            display_name="Administrateur",
        )
    if employee_email and employee_password:
        agent_mb = (getattr(settings, "agent_mailbox_email", None) or "").strip().lower() or employee_email
        doc = await create_user(
            db,
            email=employee_email,
            password=employee_password,
            role=ROLE_EMPLOYEE,
            display_name="Employé",
        )
        await _users(db).update_one(
            {"_id": doc["_id"]},
            {"$set": {"supervised_mailbox": agent_mb, "updated_at": _utcnow()}},
        )
