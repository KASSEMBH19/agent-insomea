from src.pfe_agent.tools.phishing import analyze_text
from src.pfe_agent.tools.rules import parse_rules, decide_gmail_rules
from src.pfe_agent.scoring import compute_risk
from src.pfe_agent.tools.attachment_extract import extract_text_from_bytes


def test_phishing_detects_urls_and_sensitive_intent():
    a = analyze_text(text="Urgent! verify your account: https://bit.ly/xyz", threshold="medium")
    assert a.score >= 4
    assert a.blocked is True


def test_rules_deny_domain():
    rules = parse_rules('{"deny_from_domains":["evil.com"]}')
    d = decide_gmail_rules(rules=rules, from_email="a@evil.com", subject="hi")
    assert d.action == "deny"


def test_rules_subject_needs_review():
    rules = parse_rules('{"subject_rules":[{"match":"facture|invoice","action":"needs_review"}]}')
    d = decide_gmail_rules(rules=rules, from_email="a@good.com", subject="Facture 2026")
    assert d.action == "needs_review"


def test_scoring_high_when_content_safety_blocked():
    r = compute_risk(
        provider="gmail_incoming",
        payload={"gmail": {"has_attachments": False}},
        message_text="hello",
        llm_reply_text="ok",
        security_flags={"urls": [], "content_safety_blocked": True},
    )
    assert r.level == "high"


def test_attachment_extract_plain_text():
    t, note = extract_text_from_bytes(filename="note.txt", mime="text/plain", data=b"Hello PJ")
    assert note == ""
    assert "Hello" in t


def test_scoring_lower_when_attachment_text_extracted():
    r = compute_risk(
        provider="gmail_incoming",
        payload={"gmail": {"has_attachments": True, "attachments": [{"status": "extracted"}]}},
        message_text="x",
        llm_reply_text="y",
        security_flags={},
    )
    assert "has_attachments_text_extracted" in r.reasons
