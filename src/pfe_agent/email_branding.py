"""
Mise en forme HTML des réponses mail (logo INSOMEA + signature fixe).
"""

from __future__ import annotations

import base64
import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SIGNATURE_PLACEHOLDER_RE = re.compile(
    r"\[?\s*(?:votre nom|your name)\s*\]?",
    re.IGNORECASE,
)

_TRAILING_SIGNATURE_RE = re.compile(
    r"(?:\n\s*)+(?:cordialement|bien cordialement|salutations|best regards|kind regards|sincerely),?"
    r"(?:\s*\n\s*(?:\[.*?\]|.*))?\s*$",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class OutboundReply:
    plain: str
    html: str | None


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _default_logo_path() -> Path:
    return _project_root() / "assets" / "branding" / "logo-01.png"


def _logo_mime(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".svg"):
        return "image/svg+xml"
    if name.endswith(".webp") or name.endswith(".png.webp"):
        return "image/webp"
    if name.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if name.endswith(".gif"):
        return "image/gif"
    return "image/png"


def _resolve_logo_file(settings: Any) -> Path | None:
    root = _project_root()
    branding = root / "assets" / "branding"
    path_raw = (getattr(settings, "email_logo_path", None) or "").strip()

    candidates: list[Path] = []
    if path_raw:
        p = Path(path_raw)
        candidates.append(p if p.is_absolute() else root / p)
    candidates.extend(
        [
            branding / "logo-01.png",
            branding / "logo-01.png.webp",
            _default_logo_path(),
        ]
    )

    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        if path.is_file():
            return path
    return None


def _resolve_logo_src(settings: Any) -> str | None:
    url = (getattr(settings, "email_logo_url", None) or "").strip()
    if url:
        return url

    path = _resolve_logo_file(settings)
    if not path:
        return None

    data = path.read_bytes()
    mime = _logo_mime(path)
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _clean_llm_body(text: str, *, signature_name: str) -> str:
    t = (text or "").strip()
    if not t:
        return ""

    t = _SIGNATURE_PLACEHOLDER_RE.sub(signature_name, t)
    t = _TRAILING_SIGNATURE_RE.sub("", t).strip()

    lines: list[str] = []
    for line in t.splitlines():
        s = line.strip()
        if s.lower() in ("[votre nom]", "votre nom", "your name"):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def _append_plain_signature(body: str, *, signature_name: str, company: str) -> str:
    t = (body or "").strip()
    sig = f"Cordialement,\n{signature_name}\n{company}"
    if not t:
        return sig
    low = t.lower()
    if signature_name.lower() in low and company.lower() in low:
        return t
    return f"{t}\n\n{sig}"


def _text_to_html_paragraphs(text: str) -> str:
    parts: list[str] = []
    for block in re.split(r"\n\s*\n", (text or "").strip()):
        block = block.strip()
        if not block:
            continue
        inner = "<br/>".join(html.escape(line) for line in block.splitlines())
        parts.append(f'<p style="margin:0 0 12px 0;line-height:1.5;">{inner}</p>')
    return "\n".join(parts) if parts else "<p></p>"


def build_reply_html(*, body_text: str, settings: Any) -> str:
    company = (getattr(settings, "email_company_name", None) or "INSOMEA").strip()
    signature_name = (getattr(settings, "email_signature_name", None) or "kassem ben henda").strip()
    tagline = (getattr(settings, "email_company_tagline", None) or "Computer Solutions").strip()

    body_html = _text_to_html_paragraphs(body_text)
    logo_src = _resolve_logo_src(settings)

    if logo_src:
        logo_block = (
            f'<img src="{html.escape(logo_src, quote=True)}" alt="{html.escape(company)}" '
            f'style="max-width:200px;height:auto;display:block;margin-bottom:8px;" />'
        )
    else:
        logo_block = (
            f'<div style="font-size:22px;font-weight:700;color:#0078d4;">{html.escape(company)}</div>'
        )

    tagline_html = (
        f'<br/><span style="color:#888;font-size:12px;">{html.escape(tagline)}</span>' if tagline else ""
    )
    signature_html = (
        f'<p style="margin:16px 0 0 0;line-height:1.5;">Cordialement,<br/>'
        f"<strong>{html.escape(signature_name)}</strong><br/>"
        f'<span style="color:#555;">{html.escape(company)}</span>'
        f"{tagline_html}</p>"
    )

    return (
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#222;">'
        f"{body_html}"
        '<hr style="border:none;border-top:1px solid #e5e5e5;margin:20px 0;" />'
        f"{logo_block}"
        f"{signature_html}"
        "</div>"
    )


def prepare_outbound_reply(settings: Any, llm_text: str) -> OutboundReply:
    enabled = bool(getattr(settings, "email_branding_enabled", True))
    signature_name = (getattr(settings, "email_signature_name", None) or "kassem ben henda").strip()
    company = (getattr(settings, "email_company_name", None) or "INSOMEA").strip()

    body = _clean_llm_body(llm_text, signature_name=signature_name)
    plain = _append_plain_signature(body, signature_name=signature_name, company=company)

    if not enabled:
        return OutboundReply(plain=plain, html=None)

    html_body = build_reply_html(body_text=body, settings=settings)
    return OutboundReply(plain=plain, html=html_body)
