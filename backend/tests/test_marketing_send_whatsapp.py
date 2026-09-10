"""Unit tests for hardened Send WhatsApp providers, param rendering, validation, and simulator."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx

from app.marketing.engine import _execute_single_node_step
from app.marketing.graph import validate_graph
from app.marketing.simulator import simulate_workflow
from app.marketing.time_utils import utc_now
from app.marketing.whatsapp import send_meta_whatsapp, send_twilio_whatsapp


def test_meta_and_twilio_validation_and_structured_errors() -> None:
    # Empty body rejected before HTTP
    r_empty = send_meta_whatsapp(
        access_token="tok",
        phone_number_id="123",
        to_e164="+15125550123",
        message_mode="text",
        body_text="   ",
    )
    assert r_empty["ok"] is False and "empty" in r_empty["error"].lower()

    # Invalid recipient rejected
    r_bad_num = send_twilio_whatsapp(
        account_sid="AC1",
        auth_token="tok",
        from_number="+15550001111",
        to_e164="12",
        message_mode="text",
        body_text="Hi",
    )
    assert r_bad_num["ok"] is False and "invalid whatsapp recipient" in r_bad_num["error"].lower()

    # Structured Meta 429 & non-JSON 200 handling
    req_m = httpx.Request("POST", "https://graph.facebook.com/v20.0/123/messages")
    with patch(
        "app.marketing.whatsapp.httpx.post",
        return_value=httpx.Response(
            429,
            json={"error": {"message": "Throughput limit hit"}},
            request=req_m,
        ),
    ):
        r_429 = send_meta_whatsapp(
            access_token="tok",
            phone_number_id="123",
            to_e164="+15125550123",
            body_text="Hello",
        )
    assert r_429["ok"] is False
    assert "429" in r_429["error"] and "Throughput limit hit" in r_429["error"]

    with patch(
        "app.marketing.whatsapp.httpx.post",
        return_value=httpx.Response(200, text="not-json", request=req_m),
    ):
        r_nonjson = send_meta_whatsapp(
            access_token="tok",
            phone_number_id="123",
            to_e164="+15125550123",
            body_text="Hello",
        )
    assert r_nonjson["ok"] is True
    assert r_nonjson["provider_message_id"] is None

    # Twilio 401 structured message
    req_t = httpx.Request("POST", "https://api.twilio.com/2010-04-01/Accounts/AC1/Messages.json")
    with patch(
        "app.marketing.whatsapp.httpx.post",
        return_value=httpx.Response(
            401,
            json={"message": "Authenticate"},
            request=req_t,
        ),
    ):
        r_401 = send_twilio_whatsapp(
            account_sid="AC1",
            auth_token="bad",
            from_number="+15550001111",
            to_e164="+15125550123",
            body_text="Hi",
        )
    assert r_401["ok"] is False
    assert "auth error" in r_401["error"].lower() and "Authenticate" in r_401["error"]


def test_send_whatsapp_engine_preserves_commas_in_tokens_and_skips_message_log() -> None:
    auto = SimpleNamespace(id=uuid.uuid4(), name="WA Auto", lead_set_id=None)
    enr = SimpleNamespace(
        id=uuid.uuid4(),
        status="active",
        recipient_email="hi@acme.com",
        last_error=None,
        node_state_json={},
    )
    lead = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme Plumbing, LLC",  # comma inside token value!
        decision_maker="Sarah Jenkins",
        email="hi@acme.com",
        whatsapp="https://wa.me/15125550177",
        phone=None,
        mobile_phone=None,
        category="Plumber",
        website="https://acme.com",
        rating=4.9,
        reviews_count=20,
        address="1 Main",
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
    captured = {}
    fake_db = MagicMock()

    def _fake_send(_db, **kw):
        captured.update(kw)
        return {
            "ok": False,
            "skipped": True,
            "provider": "meta",
            "provider_message_id": None,
            "error": "No keys",
        }

    with (
        patch("app.marketing.engine.send_whatsapp_for_node", side_effect=_fake_send),
        patch("app.marketing.engine._log_step"),
    ):
        out = _execute_single_node_step(
            fake_db,
            automation=auto,
            enrollment=enr,
            result=lead,
            node_id="wa1",
            node={
                "id": "wa1",
                "type": "send_whatsapp",
                "data": {
                    "provider": "meta",
                    "messageMode": "template",
                    "templateName": "intro_tpl",
                    "templateParams": "{{decision_maker_first_name}}, {{name}}",
                },
            },
            outgoing_by_source={"wa1": [{"source": "wa1", "target": "end"}]},
            score_weights={},
            now_utc=utc_now(),
        )
    assert out == ("moved", "end", "default", "active")
    # Must stay 2 params even though `name` contains a comma!
    assert captured["template_params"] == ["Sarah", "Acme Plumbing, LLC"]
    # Skipped sends (missing credentials) must NOT insert a failed AutomationMessage
    fake_db.add.assert_not_called()
    assert enr.node_state_json["last_node"]["ok"] is False
    assert enr.node_state_json["last_node"]["outcome"] == "skipped"


def test_send_whatsapp_graph_validation_and_simulator() -> None:
    def _graph(wa_data):
        return {
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "wa",
                    "type": "send_whatsapp",
                    "position": {"x": 0, "y": 100},
                    "data": wa_data,
                },
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "wa"},
                {"id": "e2", "source": "wa", "target": "end"},
            ],
        }

    bad_lang = validate_graph(
        _graph(
            {
                "provider": "meta",
                "messageMode": "template",
                "templateName": "hello_world",
                "templateLang": "english (us)!!",
            }
        ),
        {},
    )
    assert any("language code" in e["message"].lower() for e in bad_lang["errors"])

    long_body = validate_graph(
        _graph({"provider": "auto", "messageMode": "text", "bodyText": "x" * 1700}),
        {},
    )
    assert long_body["valid"] is True
    assert any("1600" in w["message"] for w in long_body["warnings"])

    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Sim WA",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json=_graph(
            {"provider": "meta", "messageMode": "text", "bodyText": "Hi {{name}}!"}
        ),
    )
    lead = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme",
        email="hi@acme.com",
        suppressed=False,
        whatsapp="https://wa.me/15125550177",
        phone=None,
        mobile_phone=None,
        category="Plumber",
        website="https://acme.com",
        rating=4.5,
        reviews_count=5,
        decision_maker=None,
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
    assert [s["nodeId"] for s in sim["trace"]] == ["s", "wa", "end"]
    assert sim["trace"][1]["action"] == "would_send"
    assert "+15125550177" in sim["trace"][1]["summary"]
    assert "Hi Acme!" in sim["trace"][1]["summary"]
