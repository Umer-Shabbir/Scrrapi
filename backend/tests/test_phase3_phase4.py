"""Targeted tests for Phase 3 & Phase 4 hardening changes."""

from __future__ import annotations

import csv
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.core.rate_limit_middleware import (
    RateLimitMiddleware,
    _BoundedMemoryCounter,
    _classify_route,
)
from app.export.csv_writer import sanitize_spreadsheet_cell, write_csv
from app.export.xlsx_writer import write_xlsx
from app.marketing.enrichment.ai_qualifier import qualify_lead_with_ai


def test_sanitize_spreadsheet_cell_neutralizes_formulas_only_on_strings():
    assert sanitize_spreadsheet_cell("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert sanitize_spreadsheet_cell("+12345") == "'+12345"
    assert sanitize_spreadsheet_cell("-12345") == "'-12345"
    assert sanitize_spreadsheet_cell("@cmd") == "'@cmd"
    assert sanitize_spreadsheet_cell("\tfoo") == "'\tfoo"
    assert sanitize_spreadsheet_cell("\rbar") == "'\rbar"
    # Safe values and numbers remain unchanged
    assert sanitize_spreadsheet_cell("Acme Plumbing") == "Acme Plumbing"
    assert sanitize_spreadsheet_cell("") == ""
    assert sanitize_spreadsheet_cell(None) is None
    assert sanitize_spreadsheet_cell(-33.8688) == -33.8688
    assert sanitize_spreadsheet_cell(-5) == -5


def _fake_result(**overrides):
    defaults = {
        "category": "Plumber",
        "name": "=HYPERLINK(\"http://evil.example\")",
        "rating": 4.5,
        "is_unclaimed": False,
        "address": "123 Main St",
        "city": "Austin",
        "state": "TX",
        "country": "US",
        "zip_code": "78701",
        "phone": "+1-512-555-0100",
        "mobile_phone": None,
        "email": "@evil",
        "website": "https://example.com",
        "decision_maker": None,
        "latitude": 30.2672,
        "longitude": -97.7431,
        "sentiment_score": 0.9,
        "sentiment_label": "Positive",
        "pain_points": "-slow",
        "reviews_count": 42,
        "facebook": None,
        "instagram": None,
        "linkedin": None,
        "twitter": None,
        "youtube": None,
        "tiktok": None,
        "whatsapp": None,
        "other_socials": None,
        "tech_stack": None,
        "tags": None,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_write_csv_and_xlsx_neutralize_formula_injection(tmp_path):
    row = _fake_result()

    csv_path = tmp_path / "out.csv"
    write_csv([row], str(csv_path))
    with open(csv_path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["name"].startswith("'=")
    assert rows[0]["phone"].startswith("'+")
    assert rows[0]["email"].startswith("'@")
    assert rows[0]["pain_points"].startswith("'-")
    # Numeric negative longitude stays numeric string without leading quote
    assert rows[0]["longitude"] == "-97.7431"

    xlsx_path = tmp_path / "out.xlsx"
    write_xlsx([row], str(xlsx_path))
    wb = load_workbook(xlsx_path)
    ws = wb.active
    headers = [c.value for c in ws[1]]
    values = [c.value for c in ws[2]]
    data = dict(zip(headers, values, strict=True))
    assert data["name"].startswith("'=")
    assert data["phone"].startswith("'+")
    assert data["email"].startswith("'@")
    assert data["longitude"] == -97.7431


def test_rate_limit_route_classification():
    assert _classify_route("/api/health", "GET") is None
    assert _classify_route("/api/version", "GET") is None
    assert _classify_route("/non-api/path", "GET") is None

    assert _classify_route("/api/auth/login", "POST")[0] == "auth"
    assert _classify_route("/api/exports", "POST")[0] == "expensive"
    assert _classify_route("/api/proxies/bulk", "POST")[0] == "expensive"
    assert _classify_route("/api/webhook-deliveries/webhooks/replay-failed", "POST")[0] == (
        "expensive"
    )
    assert _classify_route("/api/webhook-deliveries/webhooks/replay-failed/", "POST")[0] == (
        "expensive"
    )
    assert _classify_route("/api/marketing/social-accounts", "POST")[0] == "expensive"
    assert _classify_route("/api/jobs", "GET")[0] == "default"


def test_bounded_memory_counter_caps_size():
    counter = _BoundedMemoryCounter(max_keys=3)
    for i in range(10):
        assert counter.incr(f"k{i}", 1, 60) == 1
    assert len(counter._entries) == 3


def test_rate_limit_middleware_returns_429_with_headers():
    mini_app = FastAPI()
    mini_app.add_middleware(RateLimitMiddleware)

    @mini_app.post("/api/auth/login")
    def login():
        return {"ok": True}

    with (
        patch.object(RateLimitMiddleware, "_get_redis", return_value=None),
        patch(
            "app.core.rate_limit_middleware.get_settings",
            return_value=SimpleNamespace(
                rate_limit_enabled=True,
                rate_limit_auth_per_min=2,
                rate_limit_expensive_per_min=2,
                rate_limit_default_per_min=10,
            ),
        ),
    ):
        client = TestClient(mini_app)
        r1 = client.post("/api/auth/login")
        r2 = client.post("/api/auth/login")
        r3 = client.post("/api/auth/login")
        assert r1.status_code == 200
        assert r1.headers["X-RateLimit-Limit"] == "2"
        assert r2.status_code == 200
        assert r2.headers["X-RateLimit-Remaining"] == "0"
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers
        assert r3.headers["X-RateLimit-Remaining"] == "0"


def test_ai_qualifier_does_not_leak_raw_exception_text():
    fake_client = MagicMock()
    fake_client.messages.create.side_effect = RuntimeError("secret-internal-token-xyz")
    with patch(
        "app.marketing.enrichment.ai_qualifier._get_anthropic_client",
        return_value=fake_client,
    ):
        res = qualify_lead_with_ai(
            _fake_result(),
            api_key="sk-test-key",
            criteria_prompt="Must be a plumber",
        )
    assert res["ok"] is False
    assert "secret-internal-token-xyz" not in res["reason"]
    assert "RuntimeError" in res["reason"]


def test_rate_limit_middleware_preserves_cors_on_429():
    from fastapi.middleware.cors import CORSMiddleware

    mini_app = FastAPI()
    mini_app.add_middleware(RateLimitMiddleware)
    mini_app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @mini_app.post("/api/auth/login")
    def login():
        return {"ok": True}

    with (
        patch.object(RateLimitMiddleware, "_get_redis", return_value=None),
        patch(
            "app.core.rate_limit_middleware.get_settings",
            return_value=SimpleNamespace(
                rate_limit_enabled=True,
                rate_limit_auth_per_min=1,
                rate_limit_expensive_per_min=2,
                rate_limit_default_per_min=10,
            ),
        ),
    ):
        client = TestClient(mini_app)
        origin = {"Origin": "http://localhost:5173"}
        assert client.post("/api/auth/login", headers=origin).status_code == 200
        blocked = client.post("/api/auth/login", headers=origin)
        assert blocked.status_code == 429
        assert blocked.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_rate_limit_middleware_redis_path_and_fallback():
    mini_app = FastAPI()
    middleware = RateLimitMiddleware(mini_app)

    fake_pipe = MagicMock()
    fake_pipe.execute.return_value = [3, True]
    fake_redis = MagicMock()
    fake_redis.pipeline.return_value = fake_pipe

    with patch.object(middleware, "_get_redis", return_value=fake_redis):
        allowed, remaining, _ = middleware._check_limit("auth", "1.2.3.4", 2)
    assert allowed is False
    assert remaining == 0
    fake_pipe.incr.assert_called_once()
    fake_pipe.expire.assert_called_once()

    # When Redis raises, middleware falls back to bounded memory counter.
    broken_redis = MagicMock()
    broken_redis.pipeline.side_effect = RuntimeError("redis down")
    with patch.object(middleware, "_get_redis", return_value=broken_redis):
        allowed2, remaining2, _ = middleware._check_limit("auth", "5.6.7.8", 2)
    assert allowed2 is True
    assert remaining2 == 1


def test_authenticate_ws_token_rejects_disabled_and_removed():
    import uuid
    from datetime import UTC, datetime

    import pytest
    from fastapi import HTTPException

    from app.api.deps import authenticate_ws_token

    uid = uuid.uuid4()
    disabled_user = SimpleNamespace(id=uid, disabled_at=datetime.now(UTC), removed_at=None)
    removed_user = SimpleNamespace(id=uid, disabled_at=None, removed_at=datetime.now(UTC))
    db = MagicMock()

    with patch("app.api.deps.decode_access_token", return_value={"sub": str(uid)}):
        db.get.return_value = disabled_user
        with pytest.raises(HTTPException) as exc1:
            authenticate_ws_token(db, "tok")
        assert exc1.value.status_code == 403

        db.get.return_value = removed_user
        with pytest.raises(HTTPException) as exc2:
            authenticate_ws_token(db, "tok")
        assert exc2.value.status_code == 403


def test_system_redis_client_sets_socket_timeout():
    from app.api.routers import system

    system._get_redis_client.cache_clear()
    with patch("app.api.routers.system.redis.Redis.from_url") as mock_from_url:
        system._get_redis_client()
        kwargs = mock_from_url.call_args.kwargs
        assert kwargs.get("socket_connect_timeout") == 2
        assert kwargs.get("socket_timeout") == 2
    system._get_redis_client.cache_clear()


def test_audit_export_csv_streams_and_escapes_formulas():
    import io
    import uuid
    from datetime import UTC, datetime

    from app.api.routers.audit import _require_owner
    from app.api.routers.audit import router as audit_router
    from app.db.models.audit_event import AuditEvent

    fake_event = AuditEvent(
        id=uuid.uuid4(),
        actor_email="=evil@example.com",
        action="login",
        target="+target",
        ip_address="127.0.0.1",
        success=True,
        created_at=datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC),
    )

    fake_scalars = MagicMock()
    fake_scalars.__iter__.return_value = iter([fake_event])
    fake_exec = MagicMock()
    fake_exec.scalars.return_value = fake_scalars
    fake_db = MagicMock()
    fake_db.execute.return_value = fake_exec

    mini_app = FastAPI()
    mini_app.include_router(audit_router, prefix="/api/audit")
    mini_app.dependency_overrides[_require_owner] = lambda: SimpleNamespace(role="owner")
    from app.api.deps import get_app_db

    mini_app.dependency_overrides[get_app_db] = lambda: fake_db

    client = TestClient(mini_app)
    resp = client.get("/api/audit/export.csv")
    assert resp.status_code == 200
    rows = list(csv.DictReader(io.StringIO(resp.text)))
    assert len(rows) == 1
    assert rows[0]["actor"] == "'=evil@example.com"
    assert rows[0]["target"] == "'+target"
    assert rows[0]["result"] == "SUCCESS"

