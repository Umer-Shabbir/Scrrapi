"""Unit tests for hardened Send Gmail OAuth, MIME building, API errors, and threading."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.marketing.engine import _execute_single_node_step
from app.marketing.gmail_oauth import GmailOAuthError, refresh_access_token
from app.marketing.graph import validate_graph
from app.marketing.mailers import (
    MailerError,
    OutboundEmail,
    SendResult,
    build_mime_message,
    send_via_gmail_api,
)
from app.marketing.simulator import simulate_workflow
from app.marketing.time_utils import utc_now


def test_build_mime_message_sanitizes_crlf_and_validates_recipient() -> None:
    msg, _ = build_mime_message(
        OutboundEmail(
            to="lead@example.com\r\nBcc: evil@attacker.com",
            from_email="me@gmail.com",
            from_name="Alice\r\nX-Injected: 1",
            subject="Hello\r\nAcme",
            body_text="Hi there",
            unsubscribe_url="https://app.local/unsub/abc",
        )
    )
    assert "\r" not in msg["Subject"] and "\n" not in msg["Subject"]
    assert msg["Subject"] == "Hello Acme"
    assert "\r" not in msg["From"] and "\n" not in msg["From"]
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    with pytest.raises(MailerError, match="Invalid recipient"):
        build_mime_message(
            OutboundEmail(
                to="not-an-email",
                from_email="me@gmail.com",
                subject="Hi",
                body_text="Body",
            )
        )


def test_send_via_gmail_api_wraps_oauth_error_and_parses_structured_errors() -> None:
    outbound = OutboundEmail(
        to="lead@example.com",
        from_email="me@gmail.com",
        subject="Hi",
        body_text="Hello",
    )

    with patch(
        "app.marketing.mailers.ensure_valid_gmail_creds",
        side_effect=GmailOAuthError("invalid_grant"),
    ):
        with pytest.raises(MailerError, match="Gmail OAuth error"):
            send_via_gmail_api({"access_token": "old"}, outbound)

    class _FakeClient:
        def __init__(self, resp):
            self._resp = resp

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, *, headers, json):
            return self._resp

    req = httpx.Request("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send")
    ok_creds = ({"access_token": "t"}, False)
    r_429 = httpx.Response(
        429, json={"error": {"message": "Quota exceeded for quota metric"}}, request=req
    )
    with (
        patch("app.marketing.mailers.ensure_valid_gmail_creds", return_value=ok_creds),
        patch("app.marketing.mailers.httpx.Client", return_value=_FakeClient(r_429)),
    ):
        with pytest.raises(MailerError, match="rate limited.*Quota exceeded"):
            send_via_gmail_api({"access_token": "t"}, outbound)

    r_401 = httpx.Response(401, json={"error": {"message": "Invalid Credentials"}}, request=req)
    with (
        patch("app.marketing.mailers.ensure_valid_gmail_creds", return_value=ok_creds),
        patch("app.marketing.mailers.httpx.Client", return_value=_FakeClient(r_401)),
    ):
        with pytest.raises(MailerError, match="auth error.*Invalid Credentials"):
            send_via_gmail_api({"access_token": "t"}, outbound)

    r_bad_json = httpx.Response(200, text="<html>oops</html>", request=req)
    with (
        patch("app.marketing.mailers.ensure_valid_gmail_creds", return_value=ok_creds),
        patch("app.marketing.mailers.httpx.Client", return_value=_FakeClient(r_bad_json)),
    ):
        with pytest.raises(MailerError, match="non-JSON"):
            send_via_gmail_api({"access_token": "t"}, outbound)


def test_refresh_access_token_surfaces_invalid_grant_message() -> None:
    req = httpx.Request("POST", "https://oauth2.googleapis.com/token")
    resp = httpx.Response(400, json={"error": "invalid_grant"}, request=req)

    class _FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, *, data):
            return resp

    settings = SimpleNamespace(
        google_oauth_client_id="cid",
        google_oauth_client_secret="csec",
    )
    with (
        patch("app.marketing.gmail_oauth.get_settings", return_value=settings),
        patch("app.marketing.gmail_oauth.httpx.Client", return_value=_FakeClient()),
    ):
        with pytest.raises(GmailOAuthError, match="revoked or expired"):
            refresh_access_token({"refresh_token": "rt_123"})


def test_send_gmail_html_only_fallback_and_cross_account_thread_guard() -> None:
    acc_a_id = uuid.uuid4()
    acc_b_id = uuid.uuid4()
    account_b = SimpleNamespace(
        id=acc_b_id,
        email_address="sender-b@gmail.com",
        sender_name="Sender B",
        provider="gmail_oauth",
        signature_text=None,
        signature_html=None,
        sent_today_date=None,
        sent_today_count=0,
        last_sent_at=None,
        last_error=None,
    )
    prior_msg = SimpleNamespace(
        email_account_id=acc_a_id,  # DIFFERENT mailbox than account_b!
        rfc_message_id="<orig@gmail.com>",
        provider_thread_id="thread-owned-by-a",
        subject="Quick question",
    )
    auto = SimpleNamespace(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        name="Gmail Auto",
        verify_mx_before_send=False,
        include_unsubscribe_footer=True,
        send_window_enabled=False,
        send_window_json=None,
    )
    enr = SimpleNamespace(
        id=uuid.uuid4(),
        status="active",
        attempts=0,
        recipient_email=None,
        variant=None,
        last_error=None,
        last_account_id=None,
        node_state_json={},
    )
    lead = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme\nCorp",
        email="owner@acme.com",
        category="Plumber",
        website="https://acme.com",
        rating=5.0,
        reviews_count=10,
        decision_maker="Jane",
        phone="555-1234",
        mobile_phone=None,
        address="1 Main St",
        city="Austin",
        state="TX",
        country="US",
        zip_code="78701",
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
    captured: dict[str, OutboundEmail] = {}

    def _fake_send(_db, _acc, outbound: OutboundEmail):
        captured["outbound"] = outbound
        return SendResult(rfc_message_id="<new@gmail.com>", provider_message_id="m2")

    fake_db = MagicMock()
    with (
        patch(
            "app.marketing.engine._select_sender_account",
            return_value=(account_b, None, None),
        ),
        patch("app.marketing.engine._latest_outbound_message", return_value=prior_msg),
        patch(
            "app.marketing.engine.build_unsubscribe_url",
            return_value='https://app.local/u?a=1&b="2"',
        ),
        patch("app.marketing.engine.send_for_account", side_effect=_fake_send),
        patch("app.marketing.engine._log_step"),
    ):
        out = _execute_single_node_step(
            fake_db,
            automation=auto,
            enrollment=enr,
            result=lead,
            node_id="g1",
            node={
                "id": "g1",
                "type": "send_gmail",
                "data": {
                    "accountIds": [str(acc_b_id)],
                    "subject": "Hello {{name}}",
                    "bodyText": "",
                    "bodyHtml": "<p>Hi <b>{{name}}</b>!</p>",
                    "replyInThread": True,
                },
            },
            outgoing_by_source={"g1": [{"source": "g1", "target": "end"}]},
            score_weights={},
            now_utc=utc_now(),
        )
    assert out == ("moved", "end", "default", "sent")
    sent = captured["outbound"]
    assert "\n" not in sent.subject
    assert sent.subject.startswith("Re: ")
    # Different sender mailbox -> must NOT leak another mailbox's Gmail threadId
    assert sent.thread_id is None
    assert sent.in_reply_to == "<orig@gmail.com>"
    # HTML-only template produces a readable plain-text fallback
    assert "Hi Acme\nCorp!" in sent.body_text
    # Unsubscribe href in HTML must escape quotes/ampersands
    assert '&amp;b=&quot;2&quot;' in (sent.body_html or "")


def test_send_gmail_graph_validation_warns_on_multi_account_reply_in_thread() -> None:
    graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "g1",
                "type": "send_gmail",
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
            {"id": "e1", "source": "s", "target": "g1"},
            {"id": "e2", "source": "g1", "target": "end"},
        ],
    }
    res = validate_graph(graph, {"a1": "gmail_oauth", "a2": "gmail_oauth"})
    assert res["valid"] is True
    assert any("new thread" in w["message"].lower() for w in res["warnings"])


def test_send_gmail_simulator_flags_missing_account_and_html_only() -> None:
    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Sim Gmail",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "g1",
                    "type": "send_gmail",
                    "position": {"x": 0, "y": 100},
                    "data": {"subject": "Hi", "bodyHtml": "<p>Hello</p>"},
                },
            ],
            "edges": [{"id": "e1", "source": "s", "target": "g1"}],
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
        sim = simulate_workflow(None, auto, lead)  # type: ignore[arg-type]
    g_step = sim["trace"][-1]
    assert g_step["action"] == "skipped"
    assert "no sender account" in g_step["summary"].lower()
