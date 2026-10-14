"""Focused regression tests for Phase 2 concurrency, deadlock, and Pass 3 fixes."""

from __future__ import annotations

import uuid
from datetime import datetime
from unittest.mock import MagicMock, patch

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routers.auth import _record_failed_login_atomic
from app.db.base import AppBase
from app.db.models.job import Job, JobTarget
from app.db.models.user import User
from app.marketing.enrichment.pattern_verify import (
    redact_query_secrets as pv_redact,
)
from app.marketing.enrichment.registries import (
    _parse_jsonp,
    lookup_companies_house,
)
from app.marketing.enrichment.registries import (
    redact_query_secrets as reg_redact,
)
from app.marketing.enrichment.xray_search import (
    _normalize_titles_clause,
    _sanitize_query_term,
    search_decision_maker,
)
from app.marketing.enrichment.xray_search import (
    redact_query_secrets as xray_redact,
)
from app.marketing.mailers import MailerError, _open_smtp, open_imap
from app.marketing.social_accounts import (
    MAX_SESSION_COOKIES,
    SocialSessionError,
    normalize_session_payload,
)
from app.scraping.bing_maps.feed import _dedupe_place_urls as bing_dedupe
from app.scraping.bing_maps.place import _validate_bing_place_url
from app.scraping.common.rate_limit import RateLimited, RateLimitTracker
from app.scraping.google_maps.place import _validate_google_place_url, get_place_data
from app.workers import control, dispatch


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AppBase.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def test_credential_redaction_and_xray_sanitization() -> None:
    leaked = (
        "Client error for url 'https://api.example.com/v1?api_key=SECRET1&api=SECRET2"
        "&key=SECRET3&guid=SECRET4&api_token=SECRET5&email=a@b.com'"
    )
    for fn in (xray_redact, pv_redact, reg_redact):
        cleaned = fn(leaked)
        for secret in ("SECRET1", "SECRET2", "SECRET3", "SECRET4", "SECRET5"):
            assert secret not in cleaned
        assert "email=a@b.com" in cleaned

    # search_decision_maker redacts api_key in summary strings
    req = httpx.Request("GET", "https://serpapi.com/search.json?api_key=TOPSECRET&q=x")
    resp = httpx.Response(500, request=req)
    mock_client = MagicMock()
    mock_client.get.side_effect = httpx.HTTPStatusError(
        f"Server error for url '{req.url}'", request=req, response=resp
    )
    out = search_decision_maker(
        business_name="Acme Corp",
        provider="serpapi",
        api_keys={"serpapi": "TOPSECRET"},
        client=mock_client,
    )
    assert out.found is False
    assert "TOPSECRET" not in out.summary
    assert "REDACTED" in out.summary

    # _sanitize_query_term caps length and _normalize_titles_clause strips quotes/parens
    assert len(_sanitize_query_term("A" * 500)) <= 120
    norm_titles = _normalize_titles_clause('(owner) "founder" ()')
    assert '"' not in norm_titles
    assert "(" not in norm_titles
    assert ")" not in norm_titles


def test_registries_url_encoding_and_jsonp_size_cap() -> None:
    # Oversized JSONP returns {} without attempting json.loads
    assert _parse_jsonp("cb(" + "x" * (3 * 1024 * 1024) + ")") == {}

    # Companies House URL-encodes company_number path segment
    s_resp = MagicMock(status_code=200)
    s_resp.json.return_value = {
        "items": [{"title": "ACME LTD", "company_number": "12/34?x=1", "company_status": "active"}]
    }
    o_resp = MagicMock(status_code=200)
    o_resp.json.return_value = {"items": []}
    mc = MagicMock()
    mc.get.side_effect = [s_resp, o_resp]
    lookup_companies_house(business_name="Acme Ltd", api_key="k", client=mc)
    officer_url = mc.get.call_args_list[1].args[0]
    assert "12%2F34%3Fx%3D1" in officer_url


async def test_cooldown_does_not_checkout_or_poison_proxy() -> None:
    mock_tracker = MagicMock()
    mock_tracker.raise_if_cooling_down.side_effect = RateLimited(
        "https://www.google.com/maps/place/foo",
        retry_after=60.0,
        reason="host in cooldown",
    )
    mock_pool = MagicMock()

    with (
        patch("app.scraping.google_maps.place.get_tracker", return_value=mock_tracker),
        patch("app.scraping.google_maps.place.get_proxy_pool", return_value=mock_pool),
    ):
        with pytest.raises(RateLimited):
            await get_place_data("https://www.google.com/maps/place/foo")

    mock_pool.get_proxy.assert_not_called()
    mock_pool.record_outcome.assert_not_called()


def test_maps_url_allowlists() -> None:
    allowed = [
        "https://www.bing.com/maps/place/acme",
        "http://bing.com/maps/place/acme2",
        "https://evil.example/maps/place/acme",
        "javascript:alert(1)//maps/place/",
        "https://www.bing.com.evil.example/maps/place/acme",
    ]
    assert bing_dedupe(allowed) == [
        "https://www.bing.com/maps/place/acme",
        "http://bing.com/maps/place/acme2",
    ]

    with pytest.raises(ValueError):
        _validate_bing_place_url("https://evil.example/maps/place/x")
    with pytest.raises(ValueError):
        _validate_google_place_url("https://evil.example/maps/place/x")
    with pytest.raises(ValueError):
        _validate_google_place_url("https://evil.google.attacker.com/maps/place/x")
    with pytest.raises(ValueError):
        _validate_google_place_url("https://google.attacker.com/maps/place/x")
    # Valid URLs do not raise
    _validate_bing_place_url("https://www.bing.com/maps/place/x")
    _validate_google_place_url("https://www.google.com/maps/place/x")
    _validate_google_place_url("https://maps.google.co.uk/maps/place/x")


def test_open_imap_passes_timeout_and_smtp_blocks_none_in_prod() -> None:
    with patch("app.marketing.mailers.imaplib.IMAP4_SSL") as ssl_cls:
        open_imap({"imap_host": "imap.example.com", "imap_security": "ssl"})
        assert ssl_cls.call_args.kwargs["timeout"] == 25

    with patch("app.marketing.mailers.imaplib.IMAP4") as plain_cls:
        open_imap({"imap_host": "imap.example.com", "imap_security": "none"})
        assert plain_cls.call_args.kwargs["timeout"] == 25

    fake_settings = MagicMock(env="production")
    with patch("app.marketing.mailers.get_settings", return_value=fake_settings):
        with pytest.raises(MailerError, match="disallowed in production"):
            _open_smtp({"smtp_host": "smtp.example.com", "smtp_security": "none"})


def test_claim_slots_rolls_back_on_error() -> None:
    mock_db = MagicMock()
    mock_db.get_bind.return_value.dialect.name = "sqlite"
    with patch("app.workers.dispatch._reclaim_lost_dispatches", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError, match="boom"):
            dispatch._claim_slots(mock_db)

    mock_db.rollback.assert_called_once()
    mock_db.commit.assert_not_called()


def test_atomic_login_lockout(db_session) -> None:
    user = User(
        id=uuid.uuid4(),
        email="lock@local.test",
        password_hash="x",
        role="owner",
        failed_login_attempts=0,
    )
    db_session.add(user)
    db_session.commit()

    with patch("app.api.routers.auth.settings") as mock_settings:
        mock_settings.login_max_failed_attempts = 3
        mock_settings.login_lockout_minutes = 15
        _record_failed_login_atomic(db_session, user.id)
        _record_failed_login_atomic(db_session, user.id)
        db_session.commit()
        refreshed = db_session.get(User, user.id)
        assert refreshed.failed_login_attempts == 2
        assert refreshed.locked_until is None

        _record_failed_login_atomic(db_session, user.id)
        db_session.commit()
        refreshed = db_session.get(User, user.id)
        assert refreshed.failed_login_attempts == 3
        assert refreshed.locked_until is not None
        assert refreshed.locked_until > datetime.utcnow()


def test_cancel_job_uses_single_dispatch_id_query(db_session) -> None:
    user = User(id=uuid.uuid4(), email="cancel@local.test", password_hash="x", role="owner")
    job = Job(id=uuid.uuid4(), source="google", status="running", created_by=user.id)
    t1 = JobTarget(
        id=uuid.uuid4(),
        job_id=job.id,
        keyword="plumber",
        location_label="Austin",
        status="running",
        dispatch_id="task-run-1",
    )
    t2 = JobTarget(
        id=uuid.uuid4(),
        job_id=job.id,
        keyword="roofer",
        location_label="Austin",
        status="queued",
        dispatch_id="task-q-1",
    )
    db_session.add_all([user, job, t1, t2])
    db_session.commit()

    select_calls = 0
    orig_execute = db_session.execute

    def counting_execute(stmt, *args, **kwargs):
        nonlocal select_calls
        sql = str(stmt).lstrip().upper()
        if sql.startswith("SELECT") and "JOB_TARGETS" in sql:
            select_calls += 1
        return orig_execute(stmt, *args, **kwargs)

    with (
        patch.object(db_session, "execute", side_effect=counting_execute),
        patch("app.workers.control._revoke") as revoke_mock,
        patch("app.workers.control.publish_job_event"),
        patch("app.workers.control.dispatch_ready_targets"),
    ):
        res = control.cancel_job(db_session, job)

    assert select_calls == 1
    assert res == {"targetsCancelled": 2, "terminated": 1}
    assert revoke_mock.call_count == 2
    status_val = db_session.execute(select(Job.status).where(Job.id == job.id)).scalar_one()
    assert status_val == "cancelled"


def test_rate_limit_tracker_evicts_and_caps_hosts() -> None:
    tracker = RateLimitTracker(base_cooldown_s=10.0, max_cooldown_s=60.0, max_hosts=3)
    for i in range(10):
        tracker.record_rate_limited(f"https://host{i}.example/page")
    assert len(tracker._hosts) <= 3


def test_social_session_payload_caps_cookies() -> None:
    too_many = [
        {"name": f"c{i}", "value": "v", "domain": ".linkedin.com"}
        for i in range(MAX_SESSION_COOKIES + 5)
    ]
    with pytest.raises(SocialSessionError, match="Too many cookies"):
        normalize_session_payload("linkedin", too_many)
