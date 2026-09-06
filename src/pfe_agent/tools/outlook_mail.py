"""
Outlook / Microsoft 365 via Microsoft Graph (messagerie).
Même logique métier que Gmail : poll → jobs outlook_incoming → worker.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

from ..settings import Settings
from ..db import enqueue_job
from .graph_auth import get_graph_access_token
from .attachment_extract import extract_text_from_bytes
from .document_intelligence import analyze_bytes_with_document_intelligence, mime_supported_by_document_intelligence

log = logging.getLogger("pfe_agent.outlook_mail")

GRAPH = "https://graph.microsoft.com/v1.0"


@dataclass(frozen=True)
class OutlookMessageView:
    message_id: str
    thread_id: str
    from_header: str | None
    from_email: str
    subject: str
    message_body: str
    original_message_id: str | None
    has_attachments: bool


def _graph_headers(settings: Settings) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {get_graph_access_token(settings)}",
        "Content-Type": "application/json",
    }


def _get_json(settings: Settings, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
    with httpx.Client(timeout=90.0) as client:
        r = client.get(f"{GRAPH}{path}", headers=_graph_headers(settings), params=params)
        r.raise_for_status()
        return r.json()


def _patch_json(settings: Settings, path: str, body: dict[str, Any]) -> None:
    with httpx.Client(timeout=90.0) as client:
        r = client.patch(f"{GRAPH}{path}", headers=_graph_headers(settings), json=body)
        r.raise_for_status()


def _post_json(settings: Settings, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    with httpx.Client(timeout=90.0) as client:
        r = client.post(f"{GRAPH}{path}", headers=_graph_headers(settings), json=body or {})
        r.raise_for_status()
        if r.text.strip():
            return r.json()
        return {}


def _html_to_text(html: str) -> str:
    if not html:
        return ""
    t = re.sub(r"(?is)<script.*?>.*?</script>", " ", html)
    t = re.sub(r"(?is)<style.*?>.*?</style>", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def _parse_from_graph_message(msg: dict[str, Any]) -> tuple[str, str, str]:
    frm = msg.get("from") or {}
    em = (frm.get("emailAddress") or {}) if isinstance(frm, dict) else {}
    name = (em.get("name") or "").strip()
    addr = (em.get("address") or "").strip()
    if name and addr:
        header = f"{name} <{addr}>"
    else:
        header = addr or name
    body = msg.get("body") or {}
    content = str(body.get("content") or "")
    ctype = str(body.get("contentType") or "").lower()
    if "html" in ctype:
        text = _html_to_text(content)
    else:
        text = content.strip()
    subj = str(msg.get("subject") or "")
    return header, addr, text


def _internet_message_id(msg: dict[str, Any]) -> str | None:
    for h in msg.get("internetMessageHeaders") or []:
        if isinstance(h, dict) and str(h.get("name") or "").lower() == "message-id":
            v = str(h.get("value") or "").strip()
            return v or None
    return None


def outlook_search_unread_inbox(settings: Settings, *, max_results: int) -> list[str]:
    params = {
        "$top": max(1, min(max_results, 50)),
        "$orderby": "receivedDateTime desc",
        "$filter": "isRead eq false",
        "$select": "id",
    }
    data = _get_json(settings, "/me/mailFolders/inbox/messages", params=params)
    return [str(m["id"]) for m in data.get("value") or [] if m.get("id")]


def outlook_get_message_view(settings: Settings, *, message_id: str) -> OutlookMessageView:
    sel = "id,subject,body,from,conversationId,internetMessageHeaders,hasAttachments"
    msg = _get_json(settings, f"/me/messages/{message_id}", params={"$select": sel})
    from_header, from_email, text = _parse_from_graph_message(msg)
    if not text.strip():
        text = (msg.get("bodyPreview") or "").strip()
    conv = str(msg.get("conversationId") or msg.get("id") or "")
    has_att = bool(msg.get("hasAttachments"))
    return OutlookMessageView(
        message_id=str(msg.get("id") or message_id),
        thread_id=conv,
        from_header=from_header or None,
        from_email=from_email,
        subject=str(msg.get("subject") or ""),
        message_body=text[:12000],
        original_message_id=_internet_message_id(msg),
        has_attachments=has_att,
    )


def outlook_extract_attachments_for_llm(
    settings: Settings,
    *,
    message_id: str,
    max_bytes_per_file: int,
    max_chars_per_file: int,
    max_chars_total: int,
) -> tuple[list[dict[str, Any]], str]:
    data = _get_json(settings, f"/me/messages/{message_id}/attachments", params={"$top": 50})
    meta: list[dict[str, Any]] = []
    text_chunks: list[str] = []
    total_chars = 0

    for att in data.get("value") or []:
        if str(att.get("@odata.type") or "") != "#microsoft.graph.fileAttachment":
            continue
        fn = str(att.get("name") or "unnamed")
        mime = str(att.get("contentType") or "")
        size = int(att.get("size") or 0)
        b64 = str(att.get("contentBytes") or "")
        row: dict[str, Any] = {
            "filename": fn,
            "mime": mime,
            "size": size,
            "status": "pending",
            "chars": 0,
            "note": "",
            "engine": "local",
        }
        if max_bytes_per_file > 0 and size > max_bytes_per_file:
            row["status"] = "skipped"
            row["note"] = f"too_large:{size}>{max_bytes_per_file}"
            meta.append(row)
            continue
        try:
            raw = base64.b64decode(b64) if b64 else b""
        except Exception as e:
            row["status"] = "error"
            row["note"] = str(e)[:200]
            meta.append(row)
            continue

        use_di = (
            getattr(settings, "document_intelligence_enabled", False)
            and (getattr(settings, "azure_document_intelligence_endpoint", None) or "").strip()
            and (getattr(settings, "azure_document_intelligence_key", None) or "").strip()
            and mime_supported_by_document_intelligence(mime, fn)
        )

        txt = ""
        row["engine"] = "local"
        if use_di:
            dtxt, dnote, dmeta = analyze_bytes_with_document_intelligence(settings, filename=fn, mime=mime, data=raw)
            if dmeta.get("duration_ms") is not None:
                row["di_duration_ms"] = dmeta["duration_ms"]
            if dmeta.get("pages") is not None:
                row["di_pages"] = dmeta["pages"]
            if dmeta.get("model_id"):
                row["di_model_id"] = dmeta["model_id"]
            if not dnote and dtxt.strip():
                txt = dtxt
                row["engine"] = "document_intelligence"
            elif dnote:
                row["di_note"] = dnote[:200]

        if not (txt or "").strip():
            ltxt, lnote = extract_text_from_bytes(filename=fn, mime=mime, data=raw)
            if lnote:
                row["status"] = "unsupported" if lnote.startswith("unsupported") else "error"
                row["note"] = lnote[:300]
                meta.append(row)
                continue
            txt = ltxt
            if row["engine"] != "document_intelligence":
                row["engine"] = "local_fallback" if use_di else "local"

        cap = max_chars_per_file if max_chars_per_file > 0 else len(txt)
        piece = (txt or "")[:cap]
        row["status"] = "extracted"
        row["chars"] = len(piece)
        meta.append(row)

        if max_chars_total > 0 and total_chars + len(piece) > max_chars_total:
            remaining = max(0, max_chars_total - total_chars)
            if remaining <= 0:
                text_chunks.append(f"[Pièce jointe tronquée — limite totale {max_chars_total}: {fn}]")
                break
            piece = piece[:remaining]
        text_chunks.append(f"--- Fichier: {fn} ({mime or 'unknown'}) ---\n{piece}")
        total_chars += len(piece)
        if max_chars_total > 0 and total_chars >= max_chars_total:
            break

    return meta, "\n\n".join(text_chunks).strip()


def outlook_create_and_send_reply(
    settings: Settings,
    *,
    message_id: str,
    reply_body_text: str,
    reply_body_html: str | None = None,
    send: bool,
) -> str:
    """
    createReply sur le message d'origine, PATCH du corps, send optionnel.
    Retourne l'id du message brouillon (ou envoyé).
    """
    draft = _post_json(settings, f"/me/messages/{message_id}/createReply", body={})
    draft_id = str(draft.get("id") or "")
    if not draft_id:
        raise RuntimeError("Graph createReply sans id de brouillon")

    body_content = (reply_body_html or reply_body_text or "").strip()
    content_type = "html" if reply_body_html else "text"
    _patch_json(
        settings,
        f"/me/messages/{draft_id}",
        {
            "body": {
                "contentType": content_type,
                "content": body_content,
            }
        },
    )

    if not send:
        return draft_id

    with httpx.Client(timeout=90.0) as client:
        r = client.post(f"{GRAPH}/me/messages/{draft_id}/send", headers=_graph_headers(settings))
        r.raise_for_status()
    return draft_id


def outlook_mark_processed(settings: Settings, *, message_id: str) -> None:
    _patch_json(settings, f"/me/messages/{message_id}", {"isRead": True})


async def outlook_poll_loop(*, settings: Settings, db, enqueue_delay_seconds: float = 0.0) -> None:
    while True:
        try:
            ids = await asyncio.to_thread(outlook_search_unread_inbox, settings, max_results=settings.outlook_poll_max_results)
            for mid in ids:
                provider_message_id = f"outlook_graph:{mid}"
                conversation_key = provider_message_id
                payload = {"message_id": mid}
                if enqueue_delay_seconds:
                    await asyncio.sleep(enqueue_delay_seconds)
                await enqueue_job(
                    db,
                    job_type="outlook_incoming",
                    provider_message_id=provider_message_id,
                    conversation_key=conversation_key,
                    payload=payload,
                    mailbox_email=(getattr(settings, "agent_mailbox_email", None) or "").strip().lower() or None,
                )
        except Exception:
            log.exception("Outlook poll erreur")

        await asyncio.sleep(settings.outlook_poll_interval_seconds)
