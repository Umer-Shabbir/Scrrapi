"""Regression tests for Phase 0 P0 security and correctness fixes."""

from datetime import UTC, datetime
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from jose import JWTError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routers.settings import _mask_key
from app.core.runtime_settings import (
    CONCURRENT_TARGETS_KEY,
    reset_to_defaults,
)
from app.core.security import (
    create_access_token,
    create_totp_pending_token,
    decode_access_token,
    utc_iso,
)
from app.db.models.setting import AppSetting
from app.main import app
from app.scraping.common.generic_email import is_generic_email
from app.scraping.common.mobile_miner import is_international_mobile_pattern
from app.scraping.common.phone_miner import phone_key
from app.scraping.common.waterfall.findymail import FindymailProvider
from app.scraping.common.waterfall.prospeo import ProspeoProvider


def test_totp_pending_token_cannot_be_used_as_access_token() -> None:
    pending = create_totp_pending_token(subject="user-123")
    with pytest.raises(JWTError):
        decode_access_token(pending)

    access = create_access_token(subject="user-123")
    payload = decode_access_token(access)
    assert payload["sub"] == "user-123"
    assert payload["typ"] == "access"


def test_utc_iso_always_appends_z() -> None:
    assert utc_iso(None) is None
    assert utc_iso(datetime(2026, 12, 29, 7, 30, 0)) == "2026-12-29T07:30:00Z"
    assert utc_iso(datetime(2026, 12, 29, 7, 30, 0, tzinfo=UTC)) == "2026-12-29T07:30:00Z"


def test_us_3xx_area_codes_not_classified_as_italian_mobile() -> None:
    assert is_international_mobile_pattern("3055550199") is False
    assert is_international_mobile_pattern("3125550100") is False
    assert is_international_mobile_pattern("393401234567") is True


def test_phone_key_preserves_north_american_area_codes() -> None:
    assert phone_key("(212) 555-0100") != phone_key("(312) 555-0100")
    assert phone_key("+1 512-555-0100") == phone_key("(512) 555-0100")
    assert phone_key("+44 20 7946 0018") == phone_key("020 7946 0018")


def test_generic_email_no_false_positive_on_personal_tokens() -> None:
    assert is_generic_email("john.team@acme.com") is False
    assert is_generic_email("sarah.sales@acme.com") is False
    assert is_generic_email("bob.office@acme.com") is False
    assert is_generic_email("noreply@acme.com") is True
    assert is_generic_email("no-reply@acme.com") is True
    assert is_generic_email("webmaster@acme.com") is True
    assert is_generic_email("postmaster@acme.com") is True


@pytest.mark.asyncio
async def test_prospeo_skips_finder_when_direct_email_found_and_filters_landlines() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "response": {
                    "emails": [
                        {
                            "email": "jane@acme.com",
                            "first_name": "Jane",
                            "last_name": "Doe",
                            "title": "Owner",
                            "phone": "+1 512-555-0100",
                        }
                    ]
                }
            },
        )

    provider = ProspeoProvider(api_key="key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await provider.enrich(
            "acme.com",
            decision_makers=[{"name": "Jane Doe", "title": "Owner"}],
            client=client,
        )

    assert len(seen_urls) == 1
    assert seen_urls[0] == ProspeoProvider.DOMAIN_SEARCH_URL
    assert res.mobile_phones == []


@pytest.mark.asyncio
async def test_findymail_does_not_search_literal_owner() -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    provider = FindymailProvider(api_key="key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await provider.enrich("acme.com", company_name="Acme Plumbing", client=client)

    assert called is False
    assert res.emails == []


def test_reset_to_defaults_preserves_marketing_keys() -> None:
    engine = create_engine("sqlite:///:memory:")
    AppSetting.__table__.create(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add(AppSetting(key=CONCURRENT_TARGETS_KEY, value="8"))
        db.add(AppSetting(key="marketing_alert_webhook_url", value="https://example.com/hook"))
        db.add(AppSetting(key="serper_api_key", value="serper-secret"))
        db.commit()

        reset_to_defaults(db)

        assert db.get(AppSetting, CONCURRENT_TARGETS_KEY) is None
        assert db.get(AppSetting, "marketing_alert_webhook_url") is not None
        assert db.get(AppSetting, "serper_api_key") is not None


def test_mask_key() -> None:
    assert _mask_key(None) is None
    assert _mask_key("") is None
    assert _mask_key("sk-ant-12345678abcd") == "••••abcd"
    assert _mask_key("abc") == "••••"


def test_schedules_preview_route_not_shadowed() -> None:
    client = TestClient(app)
    res = client.get("/api/schedules/preview", params={"cadence": "0 9 * * *", "timezone": "UTC"})
    assert res.status_code == 200
    body = res.json()
    assert "nextRuns" in body
    assert len(body["nextRuns"]) == 5
    assert all(ts.endswith("Z") for ts in body["nextRuns"])


def test_unsubscribe_html_escapes_email() -> None:
    client = TestClient(app)
    xss_email = '<script>alert(1)</script>@example.com'
    with (
        patch(
            "app.api.routers.marketing.decode_unsubscribe_token",
            return_value={"email": xss_email},
        ),
        patch("app.api.routers.marketing.apply_unsubscribe", return_value=xss_email),
    ):
        res = client.get("/api/marketing/unsubscribe/fake-token")
    assert res.status_code == 200
    assert "<script>" not in res.text
    assert "&lt;script&gt;" in res.text
