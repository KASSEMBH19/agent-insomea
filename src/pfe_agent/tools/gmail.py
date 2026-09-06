import asyncio
import base64
import logging
import os
import re
import threading
from dataclasses import dataclass
from typing import Any

from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from ..settings import Settings
from ..db import enqueue_job
from .google_auth import get_google_credentials
from .attachment_extract import extract_text_from_bytes
from .document_intelligence import analyze_bytes_with_document_intelligence, mime_supported_by_document_intelligence

log = logging.getLogger("pfe_agent.gmail")

_SERVICE_LOCK = threading.Lock()
_SERVICE_CACHE: dict[str, Any] = {}


@dataclass(frozen=True)
class GmailMessageView:
    message_id: str
    thread_id: str
    from_header: str | None
    from_email: str
    subject: str
    message_body: str
    original_message_id: str | None
    has_attachments: bool


def _b64url_decode(data: str) -> str:
    # Gmail utilise base64url (sans padding).
    raw = data.encode("utf-8")
    padded = raw + b"=" * (-len(raw) % 4)
    decoded = base64.urlsafe_b64decode(padded)
    return decoded.decode("utf-8", errors="replace")


def _extract_text_from_payload(payload: dict[str, Any]) -> tuple[str, bool]:
    """
    Retourne (text, has_attachments).
    On privilégie le `text/plain`. Sinon on tente un fallback.
    """

    has_attachments = False
    plain_parts: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        nonlocal has_attachments
        mime_type = part.get("mimeType") or ""
        filename = part.get("filename") or ""

        if filename:
            has_attachments = True

        body = part.get("body") or {}
        data = body.get("data")
        if data:
            text = _b64url_decode(data)
            if mime_type == "text/plain":
                plain_parts.append(text)

        for child in part.get("parts") or []:
            walk(child)

    walk(payload)

    if plain_parts:
        return "\n".join(plain_parts).strip(), has_attachments
    
    return "", has_attachments


def _parse_email_address(from_header: str | None) -> str:
    if not from_header:
        return ""
    # Ex: "Name <email@domain.com>"
    m = re.search(r"<([^>]+)>", from_header)
    if m:
        return m.group(1).strip()
    # Ex: email@domain.com
    m2 = re.search(r"([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})", from_header, flags=re.I)
    if m2:
        return m2.group(1).strip()
    return from_header.strip()


def get_gmail_service(settings: Settings):
    creds = get_google_credentials(settings)
    cache_key = f"{settings.gmail_credentials_file}|{settings.gmail_token_file}|{settings.gmail_user_id}|gmail_v1"
    with _SERVICE_LOCK:
        cached = _SERVICE_CACHE.get(cache_key)
        if cached is not None:
            return cached
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    with _SERVICE_LOCK:
        _SERVICE_CACHE[cache_key] = service
    return service


def ensure_label_exists(settings: Settings) -> None:
    service = get_gmail_service(settings)
    labels = service.users().labels().list(userId=settings.gmail_user_id).execute()
    found = False
    for l in labels.get("labels", []):
        if l.get("name") == settings.gmail_processed_label:
            found = True
            break
    if found:
        return

    service.users().labels().create(
        userId=settings.gmail_user_id,
        body={"name": settings.gmail_processed_label, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
    ).execute()


def gmail_search_unread_inbox(settings: Settings, *, max_results: int) -> list[str]:
    """
    Retourne une liste de messageIds.
    On exclut le label “processed” pour éviter les boucles.
    """
    service = get_gmail_service(settings)
    q = f"in:inbox is:unread -label:{settings.gmail_processed_label}"
    resp = service.users().messages().list(userId=settings.gmail_user_id, q=q, maxResults=max_results).execute()
    messages = resp.get("messages") or []
    return [m["id"] for m in messages if "id" in m]


def gmail_get_message_view(settings: Settings, *, message_id: str) -> GmailMessageView:
    service = get_gmail_service(settings)
    msg = service.users().messages().get(
        userId=settings.gmail_user_id,
        id=message_id,
        format="full",
    ).execute()

    thread_id = msg.get("threadId") or ""
    headers = msg.get("payload") or {}
    headers_list = msg.get("payload", {}).get("headers") or []
    hdr_map = {h.get("name"): h.get("value") for h in headers_list if h.get("name") and h.get("value")}

    from_header = hdr_map.get("From")
    from_email = _parse_email_address(from_header)
    subject = hdr_map.get("Subject") or ""
    original_message_id = hdr_map.get("Message-ID") or hdr_map.get("MessageId") or None

    payload = msg.get("payload") or {}
    text, has_attachments = _extract_text_from_payload(payload)

    if not text.strip():
        # Utilise snippet comme fallback pour éviter un prompt vide.
        text = (msg.get("snippet") or "").strip()

    return GmailMessageView(
        message_id=message_id,
        thread_id=thread_id,
        from_header=from_header,
        from_email=from_email,
        subject=subject,
        message_body=text[:12000],
        original_message_id=original_message_id,
        has_attachments=has_attachments,
    )


def _collect_attachment_parts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def walk(part: dict[str, Any]) -> None:
        body = part.get("body") or {}
        att_id = body.get("attachmentId")
        if att_id:
            out.append(
                {
                    "filename": part.get("filename") or "",
                    "mime": part.get("mimeType") or "",
                    "attachment_id": att_id,
                    "size": int(body.get("size") or 0),
                }
            )
        for child in part.get("parts") or []:
            walk(child)

    walk(payload)
    return out


def gmail_extract_attachments_for_llm(
    settings: Settings,
    *,
    message_id: str,
    max_bytes_per_file: int,
    max_chars_per_file: int,
    max_chars_total: int,
) -> tuple[list[dict[str, Any]], str]:
    """
    Télécharge les pièces jointes via Gmail API et extrait le texte quand c'est possible.
    Retourne (liste_meta_pour_audit_payload, bloc_texte_pour_prompt_llm).
    """
    service = get_gmail_service(settings)
    msg = service.users().messages().get(
        userId=settings.gmail_user_id,
        id=message_id,
        format="full",
    ).execute()
    payload = msg.get("payload") or {}
    parts = _collect_attachment_parts(payload)
    meta: list[dict[str, Any]] = []
    text_chunks: list[str] = []
    total_chars = 0

    for p in parts:
        fn = str(p.get("filename") or "unnamed")
        mime = str(p.get("mime") or "")
        att_id = str(p.get("attachment_id") or "")
        size = int(p.get("size") or 0)
        row: dict[str, Any] = {
            "filename": fn,
            "mime": mime,
            "size": size,
            "status": "pending",
            "chars": 0,
            "note": "",
            "engine": "local",
        }
        if not att_id:
            row["status"] = "skipped"
            row["note"] = "no_attachment_id"
            meta.append(row)
            continue
        if max_bytes_per_file > 0 and size > max_bytes_per_file:
            row["status"] = "skipped"
            row["note"] = f"too_large:{size}>{max_bytes_per_file}"
            meta.append(row)
            continue
        try:
            att = (
                service.users()
                .messages()
                .attachments()
                .get(userId=settings.gmail_user_id, messageId=message_id, id=att_id)
                .execute()
            )
            raw_b64 = att.get("data") or ""
            raw = base64.urlsafe_b64decode(raw_b64 + "=" * (-len(raw_b64) % 4))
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
        note = ""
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
                txt, note = dtxt, ""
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
            row["note"] = ""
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
                text_chunks.append(
                    f"[Pièce jointe tronquée — limite totale {max_chars_total} caractères atteinte: {fn}]"
                )
                break
            piece = piece[:remaining]
        header = f"--- Fichier: {fn} ({mime or 'unknown'}) ---"
        text_chunks.append(f"{header}\n{piece}")
        total_chars += len(piece)
        if max_chars_total > 0 and total_chars >= max_chars_total:
            break

    combined = "\n\n".join(text_chunks).strip()
    return meta, combined


def _build_reply_raw_email(
    *,
    settings: Settings,
    to_email: str,
    subject: str,
    in_reply_to: str | None,
    references: str | None,
    body_text: str,
    body_html: str | None = None,
) -> str:
    # Gmail API attend un RFC822 en base64url.
    subj = subject.strip()
    if subj and not subj.lower().startswith("re:"):
        subj = f"Re: {subj}"

    if body_html:
        msg = MIMEMultipart("alternative")
        msg.attach(MIMEText(body_text or "", _subtype="plain", _charset="utf-8"))
        msg.attach(MIMEText(body_html, _subtype="html", _charset="utf-8"))
    else:
        msg = MIMEText(body_text, _subtype="plain", _charset="utf-8")
    msg["To"] = to_email
    msg["Subject"] = subj or "Re:"
    msg["Date"] = formatdate(localtime=True)

    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references

    raw_bytes = msg.as_bytes()
    raw_b64 = base64.urlsafe_b64encode(raw_bytes).decode("utf-8")
    return raw_b64


def gmail_create_and_send_reply(
    settings: Settings,
    *,
    thread_id: str,
    to_email: str,
    subject: str,
    original_message_id: str | None,
    reply_body_text: str,
    reply_body_html: str | None = None,
    send: bool,
) -> str:
    service = get_gmail_service(settings)

    # References peut être juste Message-ID original au MVP.
    references = original_message_id
    raw = _build_reply_raw_email(
        settings=settings,
        to_email=to_email,
        subject=subject,
        in_reply_to=original_message_id,
        references=references,
        body_text=reply_body_text,
        body_html=reply_body_html,
    )

    draft_body = {
        "message": {
            "threadId": thread_id,
            "raw": raw,
        }
    }

    draft = service.users().drafts().create(userId=settings.gmail_user_id, body=draft_body).execute()
    draft_id = draft.get("id")
    if not draft_id:
        raise RuntimeError("Gmail drafts.create returned no draft id")
    if not send:
        return draft_id or ""

    # Envoi via drafts.send
    service.users().drafts().send(userId=settings.gmail_user_id, body={"id": draft_id}).execute()
    return draft_id or ""


def gmail_mark_processed(settings: Settings, *, message_id: str) -> None:
    """
    Marque le message comme lu + applique label “processed”.
    """
    service = get_gmail_service(settings)
    service.users().messages().modify(
        userId=settings.gmail_user_id,
        id=message_id,
        body={
            "removeLabelIds": ["UNREAD"],
        },
    ).execute()

    # Ajout du label par son ID (nécessaire).
    labels = service.users().labels().list(userId=settings.gmail_user_id).execute()
    target = None
    for l in labels.get("labels", []):
        if l.get("name") == settings.gmail_processed_label:
            target = l
            break
    if target and target.get("id"):
        service.users().messages().modify(
            userId=settings.gmail_user_id,
            id=message_id,
            body={
                "addLabelIds": [target["id"]],
            },
        ).execute()


async def gmail_poll_loop(*, settings: Settings, db, enqueue_delay_seconds: float = 0.0) -> None:
    """
    Polling MVP: recherche périodique d'emails non lus dans INBOX.
    """
    # MVP: si la création du label échoue, on continue quand même.
    try:
        await asyncio.to_thread(ensure_label_exists, settings)
    except Exception:
        pass

    while True:
        try:
            message_ids = await asyncio.to_thread(gmail_search_unread_inbox, settings, max_results=settings.gmail_poll_max_results)
            for message_id in message_ids:
                # Idempotence via provider_message_id unique.
                provider_message_id = f"gmail:{message_id}"
                conversation_key = provider_message_id
                payload = {"message_id": message_id}
                if enqueue_delay_seconds:
                    await asyncio.sleep(enqueue_delay_seconds)
                await enqueue_job(
                    db,
                    job_type="gmail_incoming",
                    provider_message_id=provider_message_id,
                    conversation_key=conversation_key,
                    payload=payload,
                    mailbox_email=(getattr(settings, "agent_mailbox_email", None) or "").strip().lower() or None,
                )
        except HttpError as e:
            log.warning("Gmail poll HttpError: %s", e)
        except Exception:
            log.exception("Gmail poll erreur")

        await asyncio.sleep(settings.gmail_poll_interval_seconds)

