"""Unit tests for hardened HTTP / Webhook node helpers, execution, and graph validation."""

from __future__ import annotations

import socket
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from app.marketing.engine import _fire_webhook_node
from app.marketing.graph import validate_graph
from app.marketing.webhook import (
    build_webhook_body,
    clamp_webhook_timeout,
    extract_json_path,
    format_webhook_mapped_value,
    parse_webhook_headers,
    validate_webhook_url,
)


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "ftp://hooks.example.com/x",
        "https://user:pass@hooks.example.com/x",
        "http://localhost:8000/hook",
        "http://127.0.0.1/hook",
        "http://[::1]/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://service.local/hook",
        "http://api.internal/hook",
        "http://intranet/hook",
    ],
)
def test_validate_webhook_url_blocks_unsafe_targets(bad_url: str) -> None:
    url, err = validate_webhook_url(bad_url, resolve_dns=False)
    assert url is None
    assert err


def test_validate_webhook_url_allows_public_and_blocks_private_dns_resolution() -> None:
    url, err = validate_webhook_url("https://hooks.example.com/notify", resolve_dns=False)
    assert url == "https://hooks.example.com/notify"
    assert err is None

    fake_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    with patch("app.marketing.webhook.socket.getaddrinfo", return_value=fake_info):
        blocked, b_err = validate_webhook_url("https://evil.example.com/hook", resolve_dns=True)
    assert blocked is None
    assert b_err and "blocked" in b_err.lower()


def test_parse_webhook_headers_validation_and_crlf_protection() -> None:
    headers, err = parse_webhook_headers(
        '{"X-Lead": "{{name}}", "X-Empty": null}', {"name": 'Acme "Co"'}
    )
    assert err is None
    assert headers == {"X-Lead": 'Acme "Co"'}

    _, err_bad = parse_webhook_headers("{not json}")
    assert err_bad

    _, err_arr = parse_webhook_headers('["a", "b"]')
    assert err_arr

    _, err_crlf = parse_webhook_headers('{"X-Test": "{{name}}"}', {"name": "a\r\nb"})
    assert err_crlf and "newline" in err_crlf.lower()


def test_build_webhook_body_escapes_tokens_inside_json_and_supports_plain_text() -> None:
    ctx = {"name": 'Acme "Best"\nPlumbing', "email": "hi@acme.com"}
    payload, used_fallback = build_webhook_body(
        '{"lead": "{{name}}", "email": "{{email}}", "score": 9}',
        ctx,
        {"default": True},
    )
    assert used_fallback is False
    assert payload == {"lead": 'Acme "Best"\nPlumbing', "email": "hi@acme.com", "score": 9}

    text_payload, text_fallback = build_webhook_body("Reached {{name}}", ctx, {})
    assert text_fallback is True
    assert text_payload == {"text": 'Reached Acme "Best"\nPlumbing'}


def test_extract_json_path_and_format_value() -> None:
    sample = {
        "data": {"contact": {"email": "found@acme.com"}},
        "items": [{"owner": "Sarah"}],
        "flat.key": "direct",
    }
    assert extract_json_path(sample, "data.contact.email") == "found@acme.com"
    assert extract_json_path(sample, "items.0.owner") == "Sarah"
    assert extract_json_path(sample, "flat.key") == "direct"
    assert extract_json_path(sample, "data.missing.x") is None

    assert format_webhook_mapped_value(True) is None
    assert format_webhook_mapped_value({"nested": 1}) is None
    assert format_webhook_mapped_value(["a", "b", True, 3]) == "a, b, 3"
    assert format_webhook_mapped_value("  hi  ") == "hi"


def test_clamp_webhook_timeout() -> None:
    assert clamp_webhook_timeout(None) == 12.0
    assert clamp_webhook_timeout("bad") == 12.0
    assert clamp_webhook_timeout(0) == 1.0
    assert clamp_webhook_timeout(999) == 30.0
    assert clamp_webhook_timeout(7.5) == 7.5


def test_fire_webhook_node_disables_redirects_handles_errors_and_maps_nested_fields() -> None:
    auto = SimpleNamespace(name="Test Auto")
    enr = SimpleNamespace(recipient_email="lead@acme.com", variant="a", status="active")
    lead = SimpleNamespace(
        name='Acme "Quoted"',
        email="existing@acme.com",
        phone="",
        mobile_phone=None,
        website="https://acme.com",
        decision_maker=None,
        linkedin=None,
        tech_stack=None,
        pain_points=None,
        tags=None,
        city="Austin",
        state="TX",
        country="US",
        zip_code="78701",
        category="Plumber",
        address="1 Main St",
        rating=4.8,
        reviews_count=12,
        is_unclaimed=False,
        sentiment_label=None,
        ai_icebreaker=None,
        facebook=None,
        instagram=None,
        twitter=None,
        youtube=None,
        tiktok=None,
    )

    captured: dict[str, object] = {}

    class _FakeClient:
        def __init__(self, *, timeout, follow_redirects):
            captured["timeout"] = timeout
            captured["follow_redirects"] = follow_redirects

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, method, url, *, json, headers):
            captured["method"] = method
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return httpx.Response(
                200,
                json={"data": {"email": "new@acme.com", "owner": "Sarah Jenkins"}},
                request=httpx.Request(method, url),
            )

    fake_public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    with (
        patch("app.marketing.engine.httpx.Client", _FakeClient),
        patch("app.marketing.webhook.socket.getaddrinfo", return_value=fake_public_dns),
    ):
        ok, summary, code, _, saved = _fire_webhook_node(
            auto,
            enr,
            lead,
            {
                "url": "https://hooks.example.com/enrich",
                "method": "POST",
                "timeoutSeconds": 20,
                "headersJson": '{"content-type": "application/json; charset=utf-8"}',
                "bodyJson": '{"company": "{{name}}"}',
                "overwrite": False,
                "saveResponseFields": {
                    "email": "data.email",
                    "decision_maker": "data.owner",
                },
            },
        )
    assert ok is True
    assert code == 200
    assert captured["timeout"] == 20.0
    assert captured["follow_redirects"] is False
    assert captured["json"] == {"company": 'Acme "Quoted"'}
    assert [k for k in captured["headers"] if k.lower() == "content-type"] == ["content-type"]
    # overwrite=False keeps existing email, populates missing decision_maker
    assert lead.email == "existing@acme.com"
    assert lead.decision_maker == "Sarah Jenkins"
    assert saved == ["decision_maker"]
    assert "saved decision_maker" in summary

    class _RedirectClient(_FakeClient):
        def request(self, method, url, *, json, headers):
            return httpx.Response(302, text="Found", request=httpx.Request(method, url))

    with (
        patch("app.marketing.engine.httpx.Client", _RedirectClient),
        patch("app.marketing.webhook.socket.getaddrinfo", return_value=fake_public_dns),
    ):
        ok_r, msg_r, code_r, _, _ = _fire_webhook_node(
            auto, enr, lead, {"url": "https://hooks.example.com/redir"}
        )
    assert ok_r is False and code_r == 302 and "redirect" in msg_r.lower()

    class _ErrClient(_FakeClient):
        def request(self, method, url, *, json, headers):
            return httpx.Response(
                400, text="Bad payload field xyz", request=httpx.Request(method, url)
            )

    with (
        patch("app.marketing.engine.httpx.Client", _ErrClient),
        patch("app.marketing.webhook.socket.getaddrinfo", return_value=fake_public_dns),
    ):
        ok_e, msg_e, code_e, _, _ = _fire_webhook_node(
            auto, enr, lead, {"url": "https://hooks.example.com/err"}
        )
    assert ok_e is False and code_e == 400 and "Bad payload field xyz" in msg_e


def test_webhook_graph_validation_rules() -> None:
    def _graph(wh_data):
        return {
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {"id": "w", "type": "webhook", "position": {"x": 0, "y": 100}, "data": wh_data},
            ],
            "edges": [{"id": "e1", "source": "s", "target": "w"}],
        }

    bad = validate_graph(
        _graph(
            {
                "url": "http://127.0.0.1:9000/hook",
                "method": "DELETE",
                "headersJson": "not-json",
                "bodyJson": "{broken",
                "timeoutSeconds": 60,
                "saveResponseFields": {"unknown_field": "x", "email": "e"},
            }
        ),
        {},
    )
    msgs = [e["message"] for e in bad["errors"]]
    assert any("private" in m.lower() or "loopback" in m.lower() for m in msgs)
    assert any("method" in m.lower() for m in msgs)
    assert any("headersjson" in m.lower() for m in msgs)
    assert any("bodyjson" in m.lower() for m in msgs)
    assert any("timeout" in m.lower() for m in msgs)
    assert any("unknown_field" in w["message"] for w in bad["warnings"])

    good = validate_graph(
        _graph(
            {
                "url": "https://hooks.example.com/ok",
                "method": "POST",
                "headersJson": '{"X-Key": "val"}',
                "bodyJson": '{"name": "{{name}}"}',
                "timeoutSeconds": 10,
                "saveResponseFields": {"email": "data.email"},
            }
        ),
        {},
    )
    assert good["errors"] == []
    assert [w for w in good["warnings"] if w["nodeId"] == "w"] == []
