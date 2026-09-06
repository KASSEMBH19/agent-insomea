from pfe_agent.email_branding import prepare_outbound_reply
from pfe_agent.settings import Settings


def test_prepare_outbound_replaces_placeholder_and_adds_signature():
    s = Settings()
    s.email_branding_enabled = True
    s.email_signature_name = "kassem ben henda"
    s.email_company_name = "INSOMEA"

    raw = "Bonjour,\n\nMerci pour votre message.\n\nCordialement,\n[Votre Nom]"
    out = prepare_outbound_reply(s, raw)

    assert "kassem ben henda" in out.plain
    assert "[Votre Nom]" not in out.plain
    assert "INSOMEA" in out.plain
    assert out.html is not None
    assert "kassem ben henda" in out.html
    assert "INSOMEA" in out.html
