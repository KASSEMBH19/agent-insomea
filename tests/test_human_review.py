"""Tests intervention humaine (logique sans envoi réel)."""

HUMAN_ACTIONABLE_STATUSES = ("needs_review", "done_draft_only")


def _default_reply_text(job: dict) -> str:
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    llm = result.get("llm_reply") if isinstance(result.get("llm_reply"), dict) else {}
    return str(llm.get("reply_text") or "").strip()


def test_default_reply_from_llm():
    job = {"result": {"llm_reply": {"reply_text": "Bonjour, merci pour votre message."}}}
    assert _default_reply_text(job) == "Bonjour, merci pour votre message."


def test_default_reply_empty_when_no_llm():
    job = {"result": {"reason": "important_email"}}
    assert _default_reply_text(job) == ""


def test_actionable_statuses():
    assert "needs_review" in HUMAN_ACTIONABLE_STATUSES
    assert "done_draft_only" in HUMAN_ACTIONABLE_STATUSES
