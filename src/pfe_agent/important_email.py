"""
Détection des emails « importants » pour bloquer toute réaction automatique de l'agent.
Score 0–10 ; si score >= seuil configuré → intervention humaine obligatoire (pas de LLM).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .settings import Settings


@dataclass(frozen=True)
class ImportanceAssessment:
    score: int
    reasons: list[str]
    blocks_auto_reply: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "reasons": self.reasons,
            "blocks_auto_reply": self.blocks_auto_reply,
        }


def _email_domain(addr: str) -> str:
    a = (addr or "").strip().lower()
    if "@" not in a:
        return ""
    return a.split("@", 1)[1].strip()


def _compile_patterns(raw: list[str]) -> list[re.Pattern[str]]:
    out: list[re.Pattern[str]] = []
    for p in raw:
        p = (p or "").strip()
        if not p:
            continue
        try:
            out.append(re.compile(p, re.IGNORECASE))
        except re.error:
            continue
    return out


_DEFAULT_SUBJECT_PATTERNS = [
    r"\burgent\b",
    r"\bconfidentiel\b",
    r"\bconfidential\b",
    r"\bcontrat\b",
    r"\bcontract\b",
    r"\bjuridique\b",
    r"\blegal\b",
    r"\bavocat\b",
    r"\bprocuration\b",
    r"\bplainte\b",
    r"\blitige\b",
    r"\bceo\b",
    r"\bdirecteur\b",
    r"\bpdg\b",
    r"\bboard\b",
    r"\bconseil\s+d.administration\b",
]

_DEFAULT_SENSITIVE_BODY_KEYWORDS = [
    "prodcluster",
    "cluster prod",
    "nodepool",
    "reserved instance",
    "reservation",
    "réservation",
    "sku",
    "capacity",
    "capacité",
    "screenshot",
    "ci-joint",
    "pièce jointe",
    "teams",
    "réunion-joindre",
    "meeting link",
]


def assess_email_importance(
    settings: Settings,
    *,
    from_email: str,
    subject: str,
    body: str = "",
    has_attachments: bool = False,
) -> ImportanceAssessment:
    if not getattr(settings, "important_email_enabled", True):
        return ImportanceAssessment(score=0, reasons=[], blocks_auto_reply=False)

    score = 0
    reasons: list[str] = []
    f = (from_email or "").strip().lower()
    dom = _email_domain(f)
    subj = subject or ""
    text = f"{subj}\n{body or ''}".lower()

    vip_senders = [e.strip().lower() for e in (getattr(settings, "important_email_vip_senders", []) or []) if e.strip()]
    vip_domains = [d.strip().lower() for d in (getattr(settings, "important_email_vip_domains", []) or []) if d.strip()]

    if f and f in vip_senders:
        score += 5
        reasons.append("vip_sender")
    if dom and (dom in vip_domains or any(dom.endswith("." + d) for d in vip_domains)):
        score += 4
        reasons.append("vip_domain")

    custom_patterns = list(getattr(settings, "important_email_subject_patterns", []) or [])
    patterns = _compile_patterns(custom_patterns if custom_patterns else _DEFAULT_SUBJECT_PATTERNS)
    for rx in patterns:
        if rx.search(subj) or rx.search(text):
            score += 3
            reasons.append(f"subject_pattern:{rx.pattern[:40]}")
            break

    if has_attachments and any(k in text for k in ("contrat", "contract", "nda", "accord", "signature")):
        score += 2
        reasons.append("sensitive_attachment_context")

    if any(k in f for k in ("ceo", "directeur", "pdg", "president", "dg@", "direction@")):
        score += 3
        reasons.append("executive_sender_hint")

    # Mails techniques/sensibles (production, réservations, clusters, liens meeting, pièces jointes).
    # Ces sujets nécessitent souvent une validation humaine avant toute réponse automatique.
    custom_sensitive = [k.strip().lower() for k in (getattr(settings, "important_email_sensitive_keywords", []) or []) if str(k).strip()]
    sensitive_keywords = custom_sensitive if custom_sensitive else _DEFAULT_SENSITIVE_BODY_KEYWORDS
    hits = [k for k in sensitive_keywords if k and k in text]
    if len(hits) >= 2:
        score += 4
        reasons.append("sensitive_context_keywords")
        if has_attachments:
            score += 2
            reasons.append("sensitive_context_with_attachments")

    score = min(10, score)
    threshold = int(getattr(settings, "important_email_threshold", 6) or 6)
    blocks = score >= threshold
    if blocks:
        reasons.append(f"threshold_reached:{score}>={threshold}")

    return ImportanceAssessment(score=score, reasons=reasons, blocks_auto_reply=blocks)


_REASON_LABELS: dict[str, str] = {
    "vip_sender": "Expéditeur VIP",
    "vip_domain": "Domaine VIP",
    "executive_sender_hint": "Contact direction / exécutif",
    "sensitive_attachment_context": "Pièce jointe sensible (contrat, NDA…)",
    "sensitive_context_keywords": "Sujet technique / production sensible",
    "sensitive_context_with_attachments": "Contexte sensible + pièces jointes",
}


def _tips_for_reasons(reasons: list[str], body: str) -> list[str]:
    tips: list[str] = []
    text = (body or "").lower()
    if any("vip" in r for r in reasons):
        tips.append("Prioriser une réponse rapide et personnalisée (contact sensible).")
    if any("sensitive" in r or "attachment" in r for r in reasons):
        tips.append("Vérifier les pièces jointes avant toute réponse (ne pas inventer de détails).")
    if any(k in text for k in ("cluster", "nodepool", "sku", "réservation", "reservation", "prod")):
        tips.append("Confirmer les noms de clusters, SKUs et réservations avec les captures / historique.")
    if any(k in text for k in ("teams", "meeting", "réunion")):
        tips.append("Vérifier le lien de réunion avant de proposer un créneau.")
    if any(k in text for k in ("screenshot", "ci-joint", "pièce jointe")):
        tips.append("S'appuyer uniquement sur les éléments visibles dans les PJ / captures.")
    if not tips:
        tips.append("Relire le message, valider les faits, puis rédiger une réponse prudente.")
    tips.append("Ne pas envoyer automatiquement : valider ou modifier le brouillon ci-dessous.")
    return tips


def build_important_email_tips_draft(
    *,
    from_email: str,
    subject: str,
    body: str,
    imp: ImportanceAssessment,
) -> str:
    """Brouillon interne (boîte de réception) avec astuces — pas d'envoi auto."""
    reason_lines = []
    for r in imp.reasons:
        if r.startswith("threshold_reached"):
            continue
        if r.startswith("subject_pattern:"):
            reason_lines.append("Motif sujet sensible détecté")
            continue
        label = _REASON_LABELS.get(r, r.replace("_", " "))
        reason_lines.append(f"• {label}")

    tips = _tips_for_reasons(imp.reasons, body)
    preview = (body or "").strip()
    if len(preview) > 600:
        preview = preview[:600] + "…"

    lines = [
        "[ASSISTANT — VALIDATION HUMAINE REQUISE]",
        "",
        f"De : {from_email or '—'}",
        f"Sujet : {subject or '—'}",
        f"Score d'importance : {imp.score}/10",
        "",
        "Raisons :",
        *(reason_lines or ["• Email classé sensible"]),
        "",
        "Astuces pour traiter ce message :",
        *[f"{i + 1}. {t}" for i, t in enumerate(tips)],
        "",
        "Extrait du message reçu :",
        preview or "—",
        "",
        "--- Proposition de réponse (à compléter / modifier avant envoi) ---",
        "",
        "Bonjour,",
        "",
        "Merci pour votre message. Nous avons bien pris en compte les éléments concernant "
        "votre demande et revenons vers vous après vérification.",
        "",
        "Cordialement,",
    ]
    return "\n".join(lines)
