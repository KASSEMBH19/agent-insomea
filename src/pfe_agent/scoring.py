from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RiskScore:
    score: int
    level: str  # low|medium|high
    reasons: list[str]


def compute_risk(*, provider: str, payload: dict[str, Any], message_text: str, llm_reply_text: str, security_flags: dict[str, Any]) -> RiskScore:
    """
    Multi-factor deterministic risk score.
    Higher score -> more conservative (draft / needs_review).
    """
    score = 0
    reasons: list[str] = []

    if provider == "gmail_incoming":
        gmail = payload.get("gmail") if isinstance(payload.get("gmail"), dict) else {}
        if isinstance(gmail, dict) and gmail.get("has_attachments"):
            atts = gmail.get("attachments") or []
            extracted = any(isinstance(a, dict) and a.get("status") == "extracted" for a in atts)
            if extracted:
                score += 1
                reasons.append("has_attachments_text_extracted")
            else:
                score += 4
                reasons.append("has_attachments_no_text_extracted")

    if provider == "outlook_incoming":
        ol = payload.get("outlook") if isinstance(payload.get("outlook"), dict) else {}
        if isinstance(ol, dict) and ol.get("has_attachments"):
            atts = ol.get("attachments") or []
            extracted = any(isinstance(a, dict) and a.get("status") == "extracted" for a in atts)
            if extracted:
                score += 1
                reasons.append("has_attachments_text_extracted")
            else:
                score += 4
                reasons.append("has_attachments_no_text_extracted")

    urls = security_flags.get("urls") or []
    if isinstance(urls, list) and urls:
        score += 1
        reasons.append("has_urls")

    if security_flags.get("prompt_injection"):
        score += 3
        reasons.append("prompt_injection")

    if security_flags.get("phishing_in_blocked"):
        score += 6
        reasons.append("phishing_in_blocked")

    if security_flags.get("phishing_out_blocked"):
        score += 6
        reasons.append("phishing_out_blocked")

    if security_flags.get("content_safety_blocked"):
        score += 6
        reasons.append("content_safety_blocked")

    if security_flags.get("content_safety_error"):
        score += 4
        reasons.append("content_safety_error")

    # Very short replies can be risky (hallucination / incomplete)
    if (llm_reply_text or "").strip() and len((llm_reply_text or "").strip()) < 40:
        score += 1
        reasons.append("reply_too_short")

    # Determine level
    if score >= 6:
        level = "high"
    elif score >= 3:
        level = "medium"
    else:
        level = "low"
    return RiskScore(score=score, level=level, reasons=reasons)

