"""Règles d'accès employé aux jobs email (sans dépendance MongoDB)."""

from __future__ import annotations

from typing import Any


def normalize_supervised_mailboxes(
    *,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
) -> list[str]:
    out: list[str] = []
    for raw in supervised_mailboxes or []:
        mb = (raw or "").strip().lower()
        if mb and "@" in mb and mb not in out:
            out.append(mb)
    single = (supervised_mailbox or "").strip().lower()
    if single and "@" in single and single not in out:
        out.insert(0, single)
    return out


def employee_can_access_job(
    doc: dict[str, Any],
    *,
    user_id: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
) -> bool:
    uid = (user_id or "").strip()
    mailboxes = normalize_supervised_mailboxes(
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
    )
    assigned = str(doc.get("assigned_user_id") or "").strip()
    job_mb = str(doc.get("mailbox_email") or "").strip().lower()
    if assigned and assigned == uid:
        return True
    if mailboxes and not assigned:
        if not job_mb or job_mb in mailboxes:
            return True
    return False


def employee_scope_mongo_filter(
    *,
    user_id: str,
    supervised_mailbox: str | None = None,
    supervised_mailboxes: list[str] | None = None,
) -> dict[str, Any]:
    uid = (user_id or "").strip()
    mailboxes = normalize_supervised_mailboxes(
        supervised_mailbox=supervised_mailbox,
        supervised_mailboxes=supervised_mailboxes,
    )
    clauses: list[dict[str, Any]] = []
    if uid:
        clauses.append({"assigned_user_id": uid})
    if mailboxes:
        mailbox_match: dict[str, Any]
        if len(mailboxes) == 1:
            mailbox_match = {
                "$or": [
                    {"mailbox_email": mailboxes[0]},
                    {"mailbox_email": {"$in": [None, ""]}},
                    {"mailbox_email": {"$exists": False}},
                ]
            }
        else:
            mailbox_match = {
                "$or": [
                    {"mailbox_email": {"$in": mailboxes}},
                    {"mailbox_email": {"$in": [None, ""]}},
                    {"mailbox_email": {"$exists": False}},
                ]
            }
        clauses.append(
            {
                "$and": [
                    mailbox_match,
                    {
                        "$or": [
                            {"assigned_user_id": {"$exists": False}},
                            {"assigned_user_id": None},
                            {"assigned_user_id": ""},
                        ]
                    },
                ]
            }
        )
    if not clauses:
        return {"assigned_user_id": "__none__"}
    if len(clauses) == 1:
        return clauses[0]
    return {"$or": clauses}
