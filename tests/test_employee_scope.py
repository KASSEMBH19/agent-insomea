"""Tests périmètre employé ↔ jobs."""

from src.pfe_agent.employee_access import employee_can_access_job, normalize_supervised_mailboxes


def test_assigned_user_has_access():
    doc = {"assigned_user_id": "user123", "mailbox_email": "support@insomea.com"}
    assert employee_can_access_job(doc, user_id="user123", supervised_mailbox="other@x.com") is True


def test_supervised_mailbox_unassigned():
    doc = {"mailbox_email": "support@insomea.com"}
    assert employee_can_access_job(doc, user_id="user123", supervised_mailbox="support@insomea.com") is True


def test_wrong_mailbox_denied():
    doc = {"mailbox_email": "other@insomea.com", "assigned_user_id": "other"}
    assert employee_can_access_job(doc, user_id="user123", supervised_mailbox="support@insomea.com") is False


def test_legacy_empty_mailbox_unassigned():
    doc = {"mailbox_email": ""}
    assert employee_can_access_job(doc, user_id="user123", supervised_mailbox="support@insomea.com") is True


def test_multi_mailbox_access():
    doc = {"mailbox_email": "sales@insomea.com"}
    assert (
        employee_can_access_job(
            doc,
            user_id="user123",
            supervised_mailboxes=["support@insomea.com", "sales@insomea.com"],
        )
        is True
    )


def test_normalize_mailboxes_dedupes():
    assert normalize_supervised_mailboxes(
        supervised_mailbox="A@x.com",
        supervised_mailboxes=["a@x.com", "b@x.com"],
    ) == ["a@x.com", "b@x.com"]
