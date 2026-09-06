from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RuleDecision:
    action: str  # "allow" | "draft" | "needs_review" | "deny"
    reasons: list[str]
    min_confidence: float | None = None


def _email_domain(addr: str) -> str | None:
    a = (addr or "").strip().lower()
    if "@" not in a:
        return None
    return a.split("@", 1)[1].strip() or None


def _compile(rx: str) -> re.Pattern[str] | None:
    try:
        return re.compile(rx, re.IGNORECASE)
    except Exception:
        return None


def _as_list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def parse_rules(raw_json: str | None) -> dict[str, Any]:
    if not raw_json:
        return {}
    try:
        data = json.loads(raw_json)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def decide_gmail_rules(*, rules: dict[str, Any], from_email: str, subject: str) -> RuleDecision:
    """
    Simple deterministic rule engine for Gmail routing.
    Priority:
    - explicit deny allowlists/denylists
    - subject rules (regex match)
    Actions:
    - deny: skip processing (mark processed) / never send
    - needs_review: do not auto-send, mark job needs_review
    - draft: create draft only
    - allow: no restriction
    """
    reasons: list[str] = []
    dom = _email_domain(from_email or "") or ""

    allow_emails = [str(x).strip().lower() for x in _as_list(rules.get("allow_from_emails")) if str(x).strip()]
    deny_emails = [str(x).strip().lower() for x in _as_list(rules.get("deny_from_emails")) if str(x).strip()]
    allow_domains = [str(x).strip().lower() for x in _as_list(rules.get("allow_from_domains")) if str(x).strip()]
    deny_domains = [str(x).strip().lower() for x in _as_list(rules.get("deny_from_domains")) if str(x).strip()]

    f = (from_email or "").strip().lower()
    if f and f in deny_emails:
        return RuleDecision(action="deny", reasons=["deny_from_email"])
    if dom and (dom in deny_domains or any(dom.endswith("." + d) for d in deny_domains)):
        return RuleDecision(action="deny", reasons=["deny_from_domain"])

    # If allowlist exists and sender not in it -> deny
    if allow_emails and (not f or f not in allow_emails):
        return RuleDecision(action="deny", reasons=["not_in_allow_from_emails"])
    if allow_domains and (not dom or (dom not in allow_domains and not any(dom.endswith("." + d) for d in allow_domains))):
        return RuleDecision(action="deny", reasons=["not_in_allow_from_domains"])

    subj = subject or ""
    for sr in _as_list(rules.get("subject_rules")):
        if not isinstance(sr, dict):
            continue
        rx = _compile(str(sr.get("match") or ""))
        if not rx:
            continue
        if rx.search(subj):
            action = str(sr.get("action") or "needs_review").strip().lower()
            if action not in ("allow", "draft", "needs_review", "deny"):
                action = "needs_review"
            min_conf = sr.get("min_confidence")
            try:
                min_conf_f = float(min_conf) if min_conf is not None else None
            except Exception:
                min_conf_f = None
            reasons.append(f"subject_rule:{sr.get('match')}")
            return RuleDecision(action=action, reasons=reasons, min_confidence=min_conf_f)

    return RuleDecision(action="allow", reasons=[])

