from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from ..settings import Settings

log = logging.getLogger("pfe_agent.document_intelligence")


def mime_supported_by_document_intelligence(mime: str, filename: str) -> bool:
    mime_l = (mime or "").lower().split(";")[0].strip()
    fn_l = (filename or "").lower()
    if mime_l in (
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/jpg",
        "image/tiff",
        "image/tif",
        "image/bmp",
    ):
        return True
    if fn_l.endswith((".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")):
        return True
    return False


def _content_type_for_request(mime: str, filename: str) -> str:
    mime_l = (mime or "").lower().split(";")[0].strip()
    fn_l = (filename or "").lower()
    if mime_l in (
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/jpg",
        "image/tiff",
        "image/tif",
        "image/bmp",
    ):
        return mime_l if mime_l != "image/jpg" else "image/jpeg"
    if fn_l.endswith(".pdf"):
        return "application/pdf"
    if fn_l.endswith(".png"):
        return "image/png"
    if fn_l.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if fn_l.endswith((".tif", ".tiff")):
        return "image/tiff"
    if fn_l.endswith(".bmp"):
        return "image/bmp"
    return "application/octet-stream"


def _extract_text_from_analyze_result(body: dict[str, Any]) -> tuple[str, int]:
    """Parse réponse async Form Recognizer / Document Intelligence (plusieurs formes possibles)."""
    pages = 0
    ar = body.get("analyzeResult") or body.get("result", {}).get("analyzeResult") or body.get("analyzeResults")
    if isinstance(ar, dict):
        content = (ar.get("content") or "").strip()
        pl = ar.get("pages") or []
        if isinstance(pl, list):
            pages = len(pl)
        if content:
            return content, pages
        # Fallback lignes
        parts: list[str] = []
        for page in pl if isinstance(pl, list) else []:
            if not isinstance(page, dict):
                continue
            for line in page.get("lines") or []:
                if isinstance(line, dict) and line.get("content"):
                    parts.append(str(line["content"]))
        return "\n".join(parts).strip(), pages
    return "", pages


def analyze_bytes_with_document_intelligence(
    settings: Settings,
    *,
    filename: str,
    mime: str,
    data: bytes,
) -> tuple[str, str, dict[str, Any]]:
    """
    Appelle l’API REST Azure AI Document Intelligence (ressource Form Recognizer).
    Retourne (texte, note, meta). note vide si succès avec texte.
    """
    meta: dict[str, Any] = {"model_id": getattr(settings, "document_intelligence_model_id", "prebuilt-layout")}

    if not getattr(settings, "document_intelligence_enabled", False):
        return "", "di_disabled", meta

    endpoint = (getattr(settings, "azure_document_intelligence_endpoint", None) or "").strip().rstrip("/")
    key = (getattr(settings, "azure_document_intelligence_key", None) or "").strip()
    if not endpoint or not key:
        return "", "di_missing_config", meta

    if not mime_supported_by_document_intelligence(mime, filename):
        return "", "di_unsupported_mime", meta

    if not data:
        return "", "di_empty_payload", meta

    model_id = (getattr(settings, "document_intelligence_model_id", None) or "prebuilt-layout").strip()
    api_version = (getattr(settings, "document_intelligence_api_version", None) or "2023-07-31").strip()
    timeout_sec = float(getattr(settings, "document_intelligence_timeout_seconds", 120) or 120)
    content_type = _content_type_for_request(mime, filename)

    analyze_url = f"{endpoint}/formrecognizer/documentModels/{model_id}:analyze"
    t0 = time.perf_counter()

    try:
        with httpx.Client(timeout=httpx.Timeout(timeout_sec + 30.0, connect=30.0)) as client:
            r = client.post(
                analyze_url,
                params={"api-version": api_version},
                headers={
                    "Ocp-Apim-Subscription-Key": key,
                    "Content-Type": content_type,
                },
                content=data,
            )
            if r.status_code != 202:
                meta["duration_ms"] = int((time.perf_counter() - t0) * 1000)
                log.warning("Document Intelligence POST %s: %s %s", r.status_code, analyze_url, r.text[:300])
                return "", f"di_http:{r.status_code}", meta

            op_loc = r.headers.get("operation-location") or r.headers.get("Operation-Location")
            if not op_loc:
                meta["duration_ms"] = int((time.perf_counter() - t0) * 1000)
                return "", "di_no_operation_location", meta

            deadline = time.monotonic() + timeout_sec
            last_status = ""
            while time.monotonic() < deadline:
                pr = client.get(op_loc, headers={"Ocp-Apim-Subscription-Key": key})
                if pr.status_code != 200:
                    meta["duration_ms"] = int((time.perf_counter() - t0) * 1000)
                    return "", f"di_poll_http:{pr.status_code}", meta
                payload = pr.json()
                last_status = str(payload.get("status") or "")
                if last_status == "succeeded":
                    text, pages_n = _extract_text_from_analyze_result(payload)
                    meta["duration_ms"] = int((time.perf_counter() - t0) * 1000)
                    meta["pages"] = pages_n
                    if text:
                        return text, "", meta
                    return "", "di_no_text", meta
                if last_status == "failed":
                    err = payload.get("error", {})
                    meta["duration_ms"] = int((time.perf_counter() - t0) * 1000)
                    return "", f"di_failed:{err.get('code', '')}:{(err.get('message') or '')[:120]}", meta
                time.sleep(1.0)

            meta["duration_ms"] = int((time.perf_counter() - t0) * 1000)
            return "", f"di_timeout:last={last_status}", meta
    except httpx.RequestError as e:
        meta["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        log.warning("Document Intelligence request error: %s", e)
        return "", f"di_network:{type(e).__name__}", meta
    except Exception as e:
        meta["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        log.warning("Document Intelligence error: %s", e, exc_info=True)
        return "", f"di_error:{type(e).__name__}", meta
