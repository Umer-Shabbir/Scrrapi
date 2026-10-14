"""Targeted unit tests for Phase 1 Critical Security Hardening."""

from __future__ import annotations

import base64
import hashlib
import hmac
import socket
import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.deps import get_api_key, get_app_db, get_current_user, require_owner
from app.api.routers.exports import _resolve_export_path
from app.api.routers.integrations import _sign_oauth_state, _verify_oauth_state
from app.api.routers.suppression import _escape_like
from app.api.routers.team import enable_member
from app.core.config import get_settings
from app.db.models.setting import AppSetting
from app.main import app
from app.marketing.enrichment.keys import get_enrichment_key, set_enrichment_key
from app.marketing.html_sanitize import sanitize_signature_html
from app.marketing.messaging_keys import (
    get_messaging_key,
    get_messaging_key_status,
    set_messaging_key,
)
from app.marketing.webhook import safe_httpx_request, validate_webhook_url
from app.marketing.whatsapp import verify_twilio_signature

# ------------------------------------------------------------------ SSRF guards


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://[::ffff:127.0.0.1]/hook",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://0.0.0.0/hook",
        "http://[::]/hook",
        "http://127.1/hook",
        "http://0x7f.0.0.1/hook",
        "http://2130706433/hook",
        "http://0177.0.0.1/hook",
        "http://0x08080808/hook",
    ],
)
def test_validate_webhook_url_blocks_ipv4_mapped_and_non_canonical_ips(bad_url: str) -> None:
    url, err = validate_webhook_url(bad_url, resolve_dns=False)
    assert url is None
    assert err


def test_validate_webhook_url_fails_closed_on_dns_error() -> None:
    with patch("app.marketing.webhook.socket.getaddrinfo", side_effect=socket.gaierror("fail")):
        url, err = validate_webhook_url("https://unresolvable.example.com/hook", resolve_dns=True)
    assert url is None
    assert err and "resolved" in err.lower()


def test_safe_httpx_request_blocks_private_redirect_and_caps_bytes() -> None:
    def handler_redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/secret"})

    public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    with (
        patch("app.marketing.webhook.socket.getaddrinfo", return_value=public_info),
        httpx.Client(transport=httpx.MockTransport(handler_redirect)) as client,
    ):
        with pytest.raises(httpx.InvalidURL):
            safe_httpx_request("GET", "https://example.com/start", client=client)

    def handler_big(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"A" * 5000)

    with (
        patch("app.marketing.webhook.socket.getaddrinfo", return_value=public_info),
        httpx.Client(transport=httpx.MockTransport(handler_big)) as client,
    ):
        resp, body = safe_httpx_request(
            "GET", "https://example.com/big", client=client, max_bytes=128
        )
    assert resp.status_code == 200
    assert len(body) == 128


# ------------------------------------------------------------ Webhook HMAC auth


def test_verify_twilio_signature_valid_and_invalid() -> None:
    url = "https://app.example.com/api/marketing/webhooks/whatsapp/twilio"
    params = {"Body": "STOP", "From": "whatsapp:+15551234567"}
    token = "twilio_secret_token"
    s = url + "BodySTOPFromwhatsapp:+15551234567"
    sig = base64.b64encode(hmac.new(token.encode(), s.encode(), hashlib.sha1).digest()).decode()

    assert verify_twilio_signature(url, params, sig, token) is True
    assert verify_twilio_signature(url, params, sig + "x", token) is False
    assert verify_twilio_signature(url, params, None, token) is False
    assert verify_twilio_signature(url, params, sig, "") is False


def test_meta_and_twilio_webhooks_fail_closed_when_secret_missing() -> None:
    fake_db = MagicMock()
    app.dependency_overrides[get_app_db] = lambda: fake_db
    try:
        client = TestClient(app)
        with patch(
            "app.api.routers.marketing_extensions.get_messaging_key", return_value=None
        ):
            r_meta = client.post(
                "/api/marketing/webhooks/whatsapp/meta", json={"entry": []}
            )
            r_twilio = client.post(
                "/api/marketing/webhooks/whatsapp/twilio",
                data={"From": "whatsapp:+15551234567", "Body": "STOP"},
            )
        assert r_meta.status_code == 503
        assert r_twilio.status_code == 503
    finally:
        app.dependency_overrides.clear()


def test_meta_webhook_rejects_bad_signature_with_403() -> None:
    fake_db = MagicMock()
    app.dependency_overrides[get_app_db] = lambda: fake_db
    try:
        client = TestClient(app)
        with patch(
            "app.api.routers.marketing_extensions.get_messaging_key",
            return_value="super_secret",
        ):
            resp = client.post(
                "/api/marketing/webhooks/whatsapp/meta",
                json={"entry": []},
                headers={"X-Hub-Signature-256": "sha256=deadbeef"},
            )
        assert resp.status_code == 403
    finally:
        app.dependency_overrides.clear()


# -------------------------------------------------------------- HTML sanitizer


def test_sanitize_signature_html_strips_xss_and_keeps_safe_markup() -> None:
    dirty = (
        '<p onclick="evil()">Hi <strong>Sarah</strong>'
        "<script>alert(1)</script>"
        '<a href="javascript:alert(2)">Bad</a>'
        '<a href="https://example.com" target="_blank">Good</a>'
        '<img src="https://example.com/logo.png" onerror="x()" alt="Logo" />'
        '<img src="data:image/svg+xml,<svg/>" alt="BadImg" />'
        "<iframe>nope</iframe></p>"
    )
    clean = sanitize_signature_html(dirty) or ""
    assert "<script" not in clean.lower()
    assert "alert(1)" not in clean
    assert "onclick" not in clean.lower()
    assert "onerror" not in clean.lower()
    assert "javascript:" not in clean.lower()
    assert "<iframe" not in clean.lower()
    assert "data:image" not in clean.lower()
    assert "<strong>Sarah</strong>" in clean
    assert 'href="https://example.com"' in clean
    assert 'rel="noopener noreferrer"' in clean
    assert 'src="https://example.com/logo.png"' in clean


# ----------------------------------------------------------- Secrets at rest


def test_messaging_and_enrichment_keys_encrypt_at_rest_and_read_legacy_plaintext(
    monkeypatch,
) -> None:
    key = Fernet.generate_key().decode("utf-8")
    settings = get_settings()
    monkeypatch.setattr(settings, "marketing_encryption_key", key)

    store: dict[str, AppSetting] = {}

    class _FakeDB:
        def get(self, model, pk):
            return store.get(pk)

        def add(self, obj):
            store[obj.key] = obj

        def delete(self, obj):
            store.pop(obj.key, None)

        def commit(self):
            pass

    db = _FakeDB()
    set_messaging_key(db, "twilioAuthToken", "my-super-secret-token")  # type: ignore[arg-type]
    raw_stored = store["msg_twilio_auth_token"].value
    assert raw_stored.startswith("enc:v1:")
    assert "my-super-secret-token" not in raw_stored
    assert get_messaging_key(db, "twilioAuthToken") == "my-super-secret-token"  # type: ignore[arg-type]

    status_payload = get_messaging_key_status(db)  # type: ignore[arg-type]
    entry = status_payload["keys"]["twilioAuthToken"]  # type: ignore[index]
    assert entry["configured"] is True
    assert entry["value"] is None
    assert "my-super-secret-token" not in str(entry["masked"])

    # Legacy plaintext row remains readable
    store["msg_meta_whatsapp_app_secret"] = AppSetting(
        key="msg_meta_whatsapp_app_secret",
        value="legacy-plaintext-secret",
        updated_at=datetime.utcnow(),
    )
    assert get_messaging_key(db, "metaWhatsappAppSecret") == "legacy-plaintext-secret"  # type: ignore[arg-type]

    # Enrichment keys also encrypt at rest
    set_enrichment_key(db, "serperApiKey", "serper-secret-xyz")  # type: ignore[arg-type]
    assert store["enrichment_serper_api_key"].value.startswith("enc:v1:")
    assert "serper-secret-xyz" not in store["enrichment_serper_api_key"].value
    assert get_enrichment_key(db, "serperApiKey") == "serper-secret-xyz"  # type: ignore[arg-type]


# ------------------------------------------- Exports / OAuth / Suppression / Team


def test_resolve_export_path_blocks_traversal(tmp_path, monkeypatch) -> None:
    export_dir = tmp_path / "exports"
    export_dir.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret")
    inside = export_dir / "ok.csv"
    inside.write_text("a,b\n1,2\n")

    settings = get_settings()
    monkeypatch.setattr(settings, "export_dir", str(export_dir))

    assert _resolve_export_path(str(inside)) == inside.resolve()
    assert _resolve_export_path(str(outside)) is None
    assert _resolve_export_path(str(export_dir / ".." / "secret.txt")) is None


def test_oauth_state_sign_and_verify() -> None:
    uid = str(uuid.uuid4())
    state = _sign_oauth_state("hubspot", uid)
    assert _verify_oauth_state("hubspot", uid, state) is True
    assert _verify_oauth_state("pipedrive", uid, state) is False
    assert _verify_oauth_state("hubspot", str(uuid.uuid4()), state) is False
    assert _verify_oauth_state("hubspot", uid, state + "0") is False
    assert _verify_oauth_state("hubspot", uid, None) is False


def test_escape_like_escapes_wildcards() -> None:
    assert _escape_like("100%_off\\deal") == "100\\%\\_off\\\\deal"


def test_require_owner_blocks_non_owner() -> None:
    viewer = SimpleNamespace(role="viewer")
    operator = SimpleNamespace(role="operator")
    owner = SimpleNamespace(role="owner")
    assert require_owner(owner) is owner  # type: ignore[arg-type]
    with pytest.raises(HTTPException) as exc1:
        require_owner(viewer)  # type: ignore[arg-type]
    assert exc1.value.status_code == 403
    with pytest.raises(HTTPException) as exc2:
        require_owner(operator)  # type: ignore[arg-type]
    assert exc2.value.status_code == 403


def test_get_api_key_fails_closed_when_client_is_none() -> None:
    api_key_obj = SimpleNamespace(
        expires_at=None,
        ip_allowlist="10.0.0.0/8",
        last_used_at=None,
        usage_daily=[0] * 30,
    )
    fake_db = MagicMock()
    query_mock = fake_db.query.return_value
    query_mock.filter.return_value.with_for_update.return_value.first.return_value = api_key_obj
    req = SimpleNamespace(client=None)

    with pytest.raises(HTTPException) as exc:
        get_api_key(request=req, key_str="msk_live_test", db=fake_db)  # type: ignore[arg-type]
    assert exc.value.status_code == 403


def test_enable_member_cannot_resurrect_removed_member() -> None:
    removed_user = SimpleNamespace(
        id=uuid.uuid4(),
        email="gone@example.com",
        role="operator",
        disabled_at=datetime.utcnow(),
        removed_at=datetime.utcnow(),
    )
    admin = SimpleNamespace(id=uuid.uuid4(), email="owner@example.com", role="owner")
    fake_db = MagicMock()
    fake_db.get.return_value = removed_user
    req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})

    with pytest.raises(HTTPException) as exc:
        enable_member(
            request=req,  # type: ignore[arg-type]
            user_id=str(removed_user.id),
            admin=admin,  # type: ignore[arg-type]
            db=fake_db,
        )
    assert exc.value.status_code == 409


def test_viewer_blocked_from_messaging_keys_and_proxies_and_suppression() -> None:
    viewer = SimpleNamespace(id=uuid.uuid4(), role="viewer", email="v@example.com")
    app.dependency_overrides[get_current_user] = lambda: viewer
    app.dependency_overrides[get_app_db] = lambda: MagicMock()
    try:
        client = TestClient(app)
        assert client.get("/api/marketing/messaging-keys").status_code == 403
        assert client.get("/api/marketing/enrichment-keys").status_code == 403
        assert client.get("/api/marketing/settings").status_code == 403
        assert client.get("/api/proxies/").status_code == 403
        assert client.get("/api/integrations/").status_code == 403
        assert client.get("/api/suppression/?kind=domain").status_code == 403
        assert client.get("/api/marketing/social-accounts").status_code == 403
        assert client.get("/api/webhook-deliveries/webhooks").status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_record_inbound_whatsapp_fails_closed_when_phone_id_missing() -> None:
    from app.api.routers.marketing_extensions import _record_inbound_whatsapp

    fake_db = MagicMock()
    with patch(
        "app.api.routers.marketing_extensions.get_messaging_key",
        return_value="123456789",
    ):
        matched = _record_inbound_whatsapp(
            fake_db,
            {
                "provider": "meta",
                "from_phone": "+15551234567",
                "to_phone": "",
                "phone_number_id": None,
                "body": "STOP",
            },
        )
    assert matched is False
    fake_db.execute.assert_not_called()

    with patch(
        "app.api.routers.marketing_extensions.get_messaging_key",
        return_value="+15559876543",
    ):
        matched_twilio = _record_inbound_whatsapp(
            fake_db,
            {
                "provider": "twilio",
                "from_phone": "+15551234567",
                "to_phone": "",
                "body": "STOP",
            },
        )
    assert matched_twilio is False
    fake_db.execute.assert_not_called()


def test_safe_httpx_request_strips_sensitive_headers_on_cross_origin_redirect() -> None:
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.host == "origin-a.example.com":
            return httpx.Response(302, headers={"Location": "https://origin-b.example.com/final"})
        return httpx.Response(200, content=b"ok")

    public_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    with (
        patch("app.marketing.webhook.socket.getaddrinfo", return_value=public_info),
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
    ):
        resp, body = safe_httpx_request(
            "GET",
            "https://origin-a.example.com/start",
            client=client,
            headers={
                "Authorization": "Bearer secret",
                "Cookie": "sid=abc",
                "X-Custom": "keep-me",
            },
        )
    assert resp.status_code == 200
    assert body == b"ok"
    assert len(seen_headers) == 2
    assert "authorization" not in {k.lower() for k in seen_headers[1]}
    assert "cookie" not in {k.lower() for k in seen_headers[1]}
    assert seen_headers[1].get("x-custom") == "keep-me"


def test_resolve_export_path_rejects_export_root_itself(tmp_path) -> None:
    fake_settings = SimpleNamespace(export_dir=str(tmp_path))
    with patch("app.api.routers.exports.get_settings", return_value=fake_settings):
        assert _resolve_export_path(str(tmp_path)) is None
        assert _resolve_export_path(str(tmp_path / "file.csv")) == (tmp_path / "file.csv").resolve()
