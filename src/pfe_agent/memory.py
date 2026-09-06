from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from .settings import Settings

log = logging.getLogger("pfe_agent.memory")


@dataclass(frozen=True)
class MemoryUpdate:
    summary: str
    action_items: list[str]


def _safe_str(v: Any, *, max_len: int) -> str:
    t = (v or "") if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return (t or "").strip()[:max_len]


def build_thread_context(*, gmail_from: str, subject: str, latest_body: str, prior_summary: str | None, prior_actions: list[str] | None) -> dict[str, Any]:
    return {
        "email": {"from": gmail_from, "subject": subject, "latest_body": _safe_str(latest_body, max_len=8000)},
        "memory": {"summary": _safe_str(prior_summary or "", max_len=2000), "action_items": (prior_actions or [])[:20]},
    }


def update_memory_via_llm(*, settings: Settings, llm_generate_json: Any, thread_ctx: dict[str, Any]) -> MemoryUpdate:
    """
    llm_generate_json is a callable compatible with llm.generate_reply(_observable) style.
    We keep it injected to avoid circular imports.
    """
    system = (
        "Tu es un assistant qui maintient une mémoire de conversation pour un thread email. "
        "Résume en 5-8 lignes maximum et extrais des points d'action concrets. "
        "Ne mets AUCUNE donnée sensible. "
        "Réponds uniquement avec du JSON valide."
    )
    user_payload = {
        "thread_context": thread_ctx,
        "output_schema": {"summary": "string", "action_items": "string[]"},
    }
    # Reuse same JSON-only contract.
    raw = llm_generate_json(system_prompt=system, user_payload=user_payload)
    try:
        data = json.loads(raw)
    except Exception:
        log.warning("memory: invalid JSON, fallback")
        return MemoryUpdate(summary="", action_items=[])
    summary = _safe_str(data.get("summary", ""), max_len=2000)
    action_items = [str(x).strip() for x in (data.get("action_items") or []) if str(x).strip()][:20]
    return MemoryUpdate(summary=summary, action_items=action_items)

