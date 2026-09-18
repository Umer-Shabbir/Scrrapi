"""Unit tests for hardened Send SMTP / IMAP connection, error handling, and validation."""

from __future__ import annotations

import smtplib
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.marketing.graph import validate_graph
from app.marketing.mailers import (
    MailerError,
    OutboundEmail,
    _normalize_mail_security,
    _open_smtp,
    _parse_mail_port,
    open_imap,
    send_via_smtp,
)
from app.marketing.mailers import (
    test_smtp_connection as check_smtp_connection,
)
from app.marketing.simulator import simulate_workflow


def test_normalize_mail_security_and_port_validation() -> None:
    assert _normalize_mail_security("ssl", "starttls") == "ssl"
    assert _normalize_mail_security("  STARTTLS ", "ssl") == "starttls"
    assert _normalize_mail_security("tls", "ssl") == "starttls"
    assert _normalize_mail_security("none", "ssl") == "none"
    assert _normalize_mail_security("", "ssl") == "ssl"
    with pytest.raises(MailerError, match="Invalid mail security mode"):
        _normalize_mail_security("plain_typo", "starttls")

    assert _parse_mail_port(None, 587, "SMTP") == 587
    assert _parse_mail_port("465", 587, "SMTP") == 465
    with pytest.raises(MailerError, match="Invalid SMTP port"):
        _parse_mail_port("abc", 587, "SMTP")
    with pytest.raises(MailerError, match="between 1 and 65535"):
        _parse_mail_port(70000, 587, "SMTP")


def test_open_smtp_and_imap_close_socket_on_login_failure() -> None:
    fake_smtp = MagicMock()
    fake_smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Bad credentials")
    with patch("app.marketing.mailers.smtplib.SMTP", return_value=fake_smtp):
        with pytest.raises(smtplib.SMTPAuthenticationError):
            _open_smtp(
                {
                    "smtp_host": "smtp.example.com",
                    "smtp_port": 587,
                    "smtp_security": "tls",
                    "smtp_username": "user",
                    "smtp_password": "wrong",
                }
            )
    fake_smtp.starttls.assert_called_once()
    fake_smtp.close.assert_called_once()

    fake_imap = MagicMock()
    fake_imap.login.side_effect = OSError("auth failed")
    with patch("app.marketing.mailers.imaplib.IMAP4_SSL", return_value=fake_imap):
        with pytest.raises(OSError):
            open_imap(
                {
                    "imap_host": "imap.example.com",
                    "imap_port": 993,
                    "imap_security": "ssl",
                    "imap_username": "user",
                    "imap_password": "wrong",
                }
            )
    fake_imap.logout.assert_called_once()


def test_send_via_smtp_and_test_connection_format_errors() -> None:
    outbound = OutboundEmail(
        to="lead@example.com",
        from_email="me@example.com",
        subject="Hi",
        body_text="Hello",
    )

    with patch(
        "app.marketing.mailers._open_smtp",
        side_effect=smtplib.SMTPAuthenticationError(535, b"5.7.8 bad"),
    ):
        with pytest.raises(MailerError, match="authentication failed"):
            check_smtp_connection({"smtp_host": "smtp.example.com"})

    with patch(
        "app.marketing.mailers._open_smtp",
        side_effect=smtplib.SMTPRecipientsRefused({"lead@example.com": (550, b"No user")}),
    ):
        with pytest.raises(MailerError, match="recipient rejected"):
            send_via_smtp({"smtp_host": "smtp.example.com"}, outbound)

    # Invalid security mode must NOT silently downgrade to plaintext SMTP
    with pytest.raises(MailerError, match="Invalid mail security mode"):
        send_via_smtp(
            {"smtp_host": "smtp.example.com", "smtp_security": "bogus"},
            outbound,
        )


def test_send_smtp_graph_validation_and_simulator_provider_warning() -> None:
    bad_graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "e1",
                "type": "send_smtp",
                "position": {"x": 0, "y": 100},
                "data": {"accountId": "a1", "subject": "Hi", "bodyText": "Body"},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "e1"}],
    }
    res = validate_graph(bad_graph, {"a1": "gmail_oauth"})
    assert res["valid"] is False
    assert any("gmail app password" in e["message"].lower() for e in res["errors"])

    multi_graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "e1",
                "type": "send_smtp",
                "position": {"x": 0, "y": 100},
                "data": {
                    "accountIds": ["a1", "a2"],
                    "subject": "Follow up",
                    "bodyText": "Checking in",
                    "replyInThread": True,
                },
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
        ],
        "edges": [
            {"id": "e1", "source": "s", "target": "e1"},
            {"id": "e2", "source": "e1", "target": "end"},
        ],
    }
    ok = validate_graph(multi_graph, {"a1": "smtp_imap", "a2": "gmail_smtp"})
    assert ok["valid"] is True
    assert any("new thread" in w["message"].lower() for w in ok["warnings"])

    acc_id = uuid.uuid4()
    bad_acc = SimpleNamespace(
        provider="gmail_oauth",
        status="connected",
        sender_name="Sender",
        email_address="sender@gmail.com",
    )
    fake_db = MagicMock()
    fake_db.get.return_value = bad_acc
    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Sim SMTP",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "e1",
                    "type": "send_smtp",
                    "position": {"x": 0, "y": 100},
                    "data": {"accountId": str(acc_id), "subject": "Hi", "bodyText": "Body"},
                },
            ],
            "edges": [{"id": "e1", "source": "s", "target": "e1"}],
        },
    )
    lead = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme",
        email="hi@acme.com",
        suppressed=False,
        category="Plumber",
        website="https://acme.com",
        rating=4.5,
        reviews_count=5,
        decision_maker=None,
        phone=None,
        mobile_phone=None,
        address=None,
        city="Austin",
        state="TX",
        country="US",
        zip_code=None,
        sentiment_label=None,
        pain_points=None,
        tech_stack=None,
        is_unclaimed=False,
        tags=None,
        ai_icebreaker=None,
        facebook=None,
        instagram=None,
        linkedin=None,
        twitter=None,
        youtube=None,
        tiktok=None,
    )
    with (
        patch("app.marketing.simulator._load_suppression_entries", return_value=[]),
        patch("app.marketing.simulator.get_score_weights", return_value={}),
    ):
        sim = simulate_workflow(fake_db, auto, lead)
    assert "incompatible provider" in sim["trace"][-1]["summary"].lower()
