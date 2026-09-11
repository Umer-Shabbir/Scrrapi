"""Unit tests for hardened Social DM / Task helpers, validation, errors, and simulator."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.marketing.graph import validate_graph
from app.marketing.simulator import simulate_workflow
from app.marketing.social_dm import (
    _try_send_social_api,
    resolve_social_target,
    send_heyreach_dm,
    send_unipile_dm,
)


def test_resolve_social_target_rejects_junk_and_normalizes_bare_urls() -> None:
    lead = SimpleNamespace(
        linkedin="javascript:alert(1), N/A, linkedin.com/in/sarah",
        instagram="none",
        facebook=None,
        twitter=None,
    )
    plat, url = resolve_social_target(lead, "auto")
    assert plat == "linkedin"
    assert url == "https://linkedin.com/in/sarah"

    plat_ig, url_ig = resolve_social_target(lead, "instagram")
    assert plat_ig == "instagram"
    assert url_ig is None


def test_unipile_ssrf_guard_and_structured_errors() -> None:
    bad_dsn = send_unipile_dm(
        api_key="k",
        dsn="http://127.0.0.1:8080",
        account_id="acc1",
        target_url="https://linkedin.com/in/x",
        platform="linkedin",
        message_text="Hi",
    )
    assert bad_dsn["ok"] is False
    assert "invalid unipile dsn" in bad_dsn["error"].lower()

    req = httpx.Request("POST", "https://api.unipile.com/api/v1/chats")
    with patch(
        "app.marketing.social_dm.httpx.post",
        return_value=httpx.Response(429, json={"message": "Too many requests"}, request=req),
    ):
        r_429 = send_unipile_dm(
            api_key="k",
            dsn="api.unipile.com",
            account_id="acc1",
            target_url="https://linkedin.com/in/x",
            platform="linkedin",
            message_text="Hi",
        )
    assert r_429["ok"] is False
    assert "429" in r_429["error"] and "Too many requests" in r_429["error"]


def test_heyreach_strips_title_and_rejects_non_linkedin() -> None:
    captured = {}

    def _fake_post(url, *, headers, json, timeout):
        captured["lead"] = json["accountLeadPairs"][0]["lead"]
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("POST", url))

    lead = SimpleNamespace(decision_maker="Sarah Jenkins, Owner", name="Acme Corp")
    with patch("app.marketing.social_dm.httpx.post", side_effect=_fake_post):
        res = send_heyreach_dm(
            api_key="hr_k",
            campaign_id="42",
            target_url="https://linkedin.com/in/sarah",
            result=lead,
            message_text="Hello Sarah",
        )
    assert res["ok"] is True
    assert captured["lead"]["firstName"] == "Sarah"
    assert captured["lead"]["lastName"] == "Jenkins"

    mismatch = _try_send_social_api(
        None,  # type: ignore[arg-type]
        provider="heyreach",
        platform="instagram",
        target_url="https://instagram.com/acme",
        result=lead,
        message_text="Hi",
    )
    assert mismatch["ok"] is False
    assert "only supports linkedin" in mismatch["error"].lower()


def test_social_dm_graph_validation_and_simulator() -> None:
    def _graph(dm_data):
        return {
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {"id": "dm", "type": "social_dm", "position": {"x": 0, "y": 100}, "data": dm_data},
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "dm"},
                {"id": "e2", "source": "dm", "target": "end"},
            ],
        }

    bad = validate_graph(
        _graph(
            {
                "dmMode": "api",
                "provider": "heyreach",
                "platform": "instagram",
                "messageText": "x" * 1600,
                "dueInDays": 500,
            }
        ),
        {},
    )
    errs = [e["message"] for e in bad["errors"]]
    warns = [w["message"] for w in bad["warnings"]]
    assert any("only supports linkedin" in m.lower() for m in errs)
    assert any("due days" in m.lower() for m in errs)
    assert any("1500" in m for m in warns)

    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Sim DM",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json=_graph(
            {
                "dmMode": "api_with_task_fallback",
                "platform": "linkedin",
                "provider": "auto",
                "messageText": "Hey {{name}}",
            }
        ),
    )
    lead = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme",
        email="hi@acme.com",
        suppressed=False,
        linkedin="https://linkedin.com/company/acme",
        instagram=None,
        facebook=None,
        twitter=None,
    )
    with (
        patch("app.marketing.simulator._load_suppression_entries", return_value=[]),
        patch("app.marketing.simulator.get_score_weights", return_value={}),
    ):
        sim = simulate_workflow(None, auto, lead)  # type: ignore[arg-type]
    assert [s["nodeId"] for s in sim["trace"]] == ["s", "dm", "end"]
    assert sim["trace"][1]["action"] == "would_send"
    assert "linkedin.com/company/acme" in sim["trace"][1]["summary"]
