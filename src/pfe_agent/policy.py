from .llm import LLMReply
from .settings import Settings


def contains_blocked_keywords(settings: Settings, text: str) -> bool:
    t = (text or "").lower()
    return any(k.lower() in t for k in settings.blocked_send_keywords)


def decide_send(*, settings: Settings, provider: str, llm_reply: LLMReply) -> tuple[bool, list[str]]:
    """
    Décide “send vs draft-only/no-send” de façon déterministe.
    Retourne (send_allowed, reasons)
    """
    reasons: list[str] = []

    if llm_reply.send is False:
        reasons.append("llm_declared_not_safe")
        return False, reasons

    if llm_reply.confidence < settings.send_confidence_threshold:
        reasons.append(f"low_confidence:{llm_reply.confidence:.2f}")
        return False, reasons

    if contains_blocked_keywords(settings, llm_reply.reply_text):
        reasons.append("blocked_keywords_in_reply")
        return False, reasons

    if llm_reply.safety_flags:
        reasons.append(f"safety_flags_present:{','.join(llm_reply.safety_flags)}")
        return False, reasons

    return True, reasons


def fallback_ack() -> str:
    # Texte minimal et prudent, pour ne pas “répondre au fond” quand on n'est pas sûr.
    return "Merci pour votre message. Je le prends en compte et je reviens vers vous dès que possible."

