from __future__ import annotations

import io
import re
from typing import Any


def _strip_html_simple(html: str) -> str:
    t = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", html)
    t = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def extract_text_from_bytes(*, filename: str, mime: str, data: bytes) -> tuple[str, str]:
    """
    Retourne (texte_extrait, note).
    note vide si OK, sinon explication courte.
    """
    mime_l = (mime or "").lower().split(";")[0].strip()
    fn_l = (filename or "").lower()

    if not data:
        return "", "empty_payload"

    # Texte brut / CSV / JSON léger
    if mime_l.startswith("text/") or mime_l in ("application/json", "application/xml"):
        try:
            s = data.decode("utf-8", errors="replace").strip()
            if not s:
                return "", "empty_text"
            return s, ""
        except Exception as e:
            return "", f"decode_error:{e}"

    if mime_l in ("text/html", "application/xhtml+xml") or fn_l.endswith(".html") or fn_l.endswith(".htm"):
        try:
            raw = data.decode("utf-8", errors="replace")
            return _strip_html_simple(raw)[:50000], ""
        except Exception as e:
            return "", f"html_decode:{e}"

    # PDF
    if mime_l == "application/pdf" or fn_l.endswith(".pdf"):
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            parts: list[str] = []
            max_pages = 40
            for i, page in enumerate(reader.pages):
                if i >= max_pages:
                    parts.append(f"\n[... {len(reader.pages) - max_pages} pages supplémentaires non incluses ...]")
                    break
                txt = page.extract_text() or ""
                if txt.strip():
                    parts.append(txt)
            out = "\n".join(parts).strip()
            if not out:
                return "", "pdf_no_extractable_text"
            return out[:120000], ""
        except Exception as e:
            return "", f"pdf_error:{e}"

    # Word .docx
    if (
        mime_l
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        or fn_l.endswith(".docx")
    ):
        try:
            from docx import Document

            doc = Document(io.BytesIO(data))
            paras = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
            out = "\n".join(paras).strip()
            if not out:
                return "", "docx_empty"
            return out[:120000], ""
        except Exception as e:
            return "", f"docx_error:{e}"

    return "", f"unsupported_type:{mime_l or 'unknown'}"
