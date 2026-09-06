"""Tests détection emails importants."""

from src.pfe_agent.important_email import assess_email_importance
from src.pfe_agent.settings import Settings


def _settings(**overrides) -> Settings:
    s = Settings()
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


def test_vip_sender_blocks_auto_reply():
    s = _settings(
        important_email_enabled=True,
        important_email_threshold=6,
        important_email_vip_senders=["ceo@insomea.com"],
    )
    r = assess_email_importance(s, from_email="ceo@insomea.com", subject="Bonjour")
    assert r.score >= 5
    assert r.blocks_auto_reply is True
    assert "vip_sender" in r.reasons


def test_low_importance_allows_auto():
    s = _settings(important_email_enabled=True, important_email_threshold=6)
    r = assess_email_importance(s, from_email="client@example.com", subject="Question simple")
    assert r.blocks_auto_reply is False


def test_subject_pattern_increases_score():
    s = _settings(important_email_enabled=True, important_email_threshold=3)
    r = assess_email_importance(s, from_email="a@b.com", subject="Contrat urgent à signer")
    assert r.score >= 3
    assert r.blocks_auto_reply is True


def test_disabled_importance_check():
    s = _settings(important_email_enabled=False, important_email_threshold=1)
    r = assess_email_importance(s, from_email="ceo@insomea.com", subject="Confidentiel")
    assert r.blocks_auto_reply is False


def test_sensitive_ops_context_triggers_human_review():
    s = _settings(important_email_enabled=True, important_email_threshold=6)
    body = (
        "ProdCluster fonctionne sur plusieurs nodepools. "
        "Les réservations SKU sont détaillées ci-joint avec screenshot et meeting link Teams."
    )
    r = assess_email_importance(
        s,
        from_email="client@example.com",
        subject="Reserved instance issue",
        body=body,
        has_attachments=True,
    )
    assert r.score >= 6
    assert r.blocks_auto_reply is True


def test_tips_draft_contains_guidance():
    s = _settings(important_email_enabled=True, important_email_threshold=6)
    body = "ProdCluster nodepools et réservations SKU — meeting Teams ci-joint."
    r = assess_email_importance(
        s,
        from_email="amine@example.com",
        subject="Reserved instance issue",
        body=body,
        has_attachments=True,
    )
    from src.pfe_agent.important_email import build_important_email_tips_draft

    draft = build_important_email_tips_draft(
        from_email="amine@example.com",
        subject="Reserved instance issue",
        body=body,
        imp=r,
    )
    assert "VALIDATION HUMAINE" in draft
    assert "Astuces" in draft
