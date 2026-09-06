from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PhishingAnalysis:
    blocked: bool
    score: int
    reasons: list[str]
    urls: list[str]
    domains: list[str]


_URL_RE = re.compile(r"(https?://[^\s)]+)", re.IGNORECASE)
_IP_URL_RE = re.compile(r"^https?://\d{1,3}(\.\d{1,3}){3}(\b|/)", re.IGNORECASE)
_PUNYCODE_RE = re.compile(r"xn--", re.IGNORECASE)


def _threshold_to_min_score(threshold: str) -> int:
    t = (threshold or "").strip().lower()
    if t == "low":
        return 2
    if t == "high":
        return 6
    return 4  # medium


def extract_urls(text: str) -> list[str]:
    return [m.group(1) for m in _URL_RE.finditer(text or "")]


def _domain(url: str) -> str | None:
    try:
        from urllib.parse import urlparse

        u = urlparse(url)
        return (u.hostname or "").lower() or None
    except Exception:
        return None


def analyze_text(*, text: str, threshold: str = "medium") -> PhishingAnalysis:
    """
    Heuristique anti-phishing (no ML):
    - détecte présence d'URLs + mots d'intent sensibles (password, OTP, verify account, urgent...)
    - détecte URLs vers IP, punycode, shorteners courants
    Retourne blocked=True si score >= seuil.
    """
    raw = text or ""
    t = raw.lower()
    urls = extract_urls(raw)[:50]
    domains = []
    for u in urls:
        d = _domain(u)
        if d:
            domains.append(d)

    score = 0
    reasons: list[str] = []

    if urls:
        score += 1
        reasons.append("has_urls")

    shorteners = {"bit.ly", "t.co", "tinyurl.com", "goo.gl", "is.gd", "cutt.ly", "rebrand.ly"}
    for u in urls:
        if _IP_URL_RE.search(u):
            score += 3
            reasons.append("url_ip_address")
            break
    for d in domains:
        if _PUNYCODE_RE.search(d):
            score += 3
            reasons.append("punycode_domain")
            break
    for d in domains:
        if d in shorteners:
            score += 2
            reasons.append("url_shortener")
            break

    intent_needles = [
        "verify your account",
        "confirm your account",
        "account suspended",
        "security alert",
        "unusual activity",
        "urgent",
        "immediately",
        "click the link",
        "login",
        "sign in",
        "mot de passe",
        "password",
        "code otp",
        "otp",
        "verification code",
        "carte bancaire",
        "credit card",
        "iban",
        "bank account",
        "wire transfer",
        "virement",
    ]
    if any(n in t for n in intent_needles):
        score += 3
        reasons.append("sensitive_intent_keywords")

    # A lot of pressure language is suspicious in combination with URLs.
    pressure = ["last chance", "final notice", "within 24 hours", "dans 24h", "dernière chance"]
    if urls and any(p in t for p in pressure):
        score += 2
        reasons.append("pressure_language")

    min_score = _threshold_to_min_score(threshold)
    blocked = score >= min_score
    return PhishingAnalysis(blocked=blocked, score=score, reasons=reasons, urls=urls, domains=domains[:50])

