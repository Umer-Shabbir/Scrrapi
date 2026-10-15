"""Tests for social account sessions and Facebook/Instagram/LinkedIn scraper nodes."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.marketing.crypto import decrypt_json, encrypt_json
from app.marketing.engine import evaluate_condition
from app.marketing.graph import validate_graph
from app.marketing.simulator import simulate_workflow
from app.marketing.social_accounts import (
    SocialSessionError,
    _detect_wall_in_url,
    can_social_account_scrape,
    has_auth_cookie,
    normalize_session_payload,
)
from app.marketing.social_scrapers import (
    SocialScrapeResult,
    apply_social_scrape_to_result,
    execute_social_scraper_node,
    extract_contact_hints,
    parse_compact_count,
    parse_facebook_html,
    parse_instagram_html,
    parse_linkedin_html,
    validate_social_url,
)
from app.marketing.tokens import build_lead_context


def test_normalize_session_payload_accepts_storage_state_and_cookie_array() -> None:
    state = normalize_session_payload(
        "linkedin",
        {
            "cookies": [
                {
                    "name": "li_at",
                    "value": "secret-token",
                    "domain": ".linkedin.com",
                    "path": "/",
                    "sameSite": "no_restriction",
                }
            ],
            "origins": [{"origin": "https://www.linkedin.com", "localStorage": []}],
        },
    )
    assert len(state["cookies"]) == 1
    assert state["cookies"][0]["sameSite"] == "None"
    assert has_auth_cookie("linkedin", state) is True

    bare_json = (
        '[{"name":"sessionid","value":"abc","domain":".instagram.com",'
        '"expirationDate":1900000000}]'
    )
    ig_state = normalize_session_payload("instagram", bare_json)
    assert len(ig_state["cookies"]) == 1
    assert ig_state["cookies"][0]["expires"] == 1900000000.0
    assert has_auth_cookie("instagram", ig_state) is True

    # Fernet round-trip
    token = encrypt_json(ig_state)
    assert "abc" not in token
    assert decrypt_json(token)["cookies"][0]["name"] == "sessionid"


def test_normalize_session_payload_rejects_wrong_domain_and_invalid_json() -> None:
    with pytest.raises(SocialSessionError, match="No cookies found"):
        normalize_session_payload(
            "facebook",
            [{"name": "foo", "value": "bar", "domain": ".example.com"}],
        )

    with pytest.raises(SocialSessionError, match="Invalid session JSON"):
        normalize_session_payload("instagram", "{not-valid-json")

    with pytest.raises(SocialSessionError, match="Unsupported social platform"):
        normalize_session_payload("myspace", [])


def test_can_social_account_scrape_enforces_status_limits_and_interval() -> None:
    now = datetime(2026, 12, 31, 12, 0, 0)
    acc = SimpleNamespace(
        status="connected",
        cooldown_until=None,
        scraped_today_count=5,
        scraped_today_date=now.date(),
        daily_scrape_limit=25,
        min_interval_s=90,
        last_scraped_at=now - timedelta(seconds=120),
    )
    allowed, retry = can_social_account_scrape(acc, now)  # type: ignore[arg-type]
    assert allowed is True and retry is None

    # Too soon after last scrape
    acc.last_scraped_at = now - timedelta(seconds=30)
    allowed, retry = can_social_account_scrape(acc, now)  # type: ignore[arg-type]
    assert allowed is False and retry == acc.last_scraped_at + timedelta(seconds=90)

    # Daily cap hit
    acc.last_scraped_at = now - timedelta(hours=2)
    acc.scraped_today_count = 25
    allowed, retry = can_social_account_scrape(acc, now)  # type: ignore[arg-type]
    assert allowed is False and retry is not None

    # Counter resets next day
    acc.scraped_today_date = (now - timedelta(days=1)).date()
    allowed, _ = can_social_account_scrape(acc, now)  # type: ignore[arg-type]
    assert allowed is True

    # Needs reauth halts immediately with no retry
    acc.status = "needs_reauth"
    allowed, retry = can_social_account_scrape(acc, now)  # type: ignore[arg-type]
    assert allowed is False and retry is None


def test_detect_wall_in_url_flags_login_checkpoints_and_rate_limits() -> None:
    assert (
        _detect_wall_in_url("facebook", "https://www.facebook.com/checkpoint/123")
        == "needs_reauth"
    )
    assert (
        _detect_wall_in_url("instagram", "https://www.instagram.com/accounts/login/")
        == "needs_reauth"
    )
    assert _detect_wall_in_url("linkedin", "https://www.linkedin.com/authwall") == "needs_reauth"
    assert (
        _detect_wall_in_url(
            "linkedin", "https://www.linkedin.com/company/acme", "Acme", "Too many requests"
        )
        == "rate_limited"
    )
    assert (
        _detect_wall_in_url("facebook", "https://www.facebook.com/acme", "Acme Plumbing", "Open")
        is None
    )


def test_validate_social_url_and_helpers() -> None:
    assert validate_social_url("javascript:alert(1), fb.com/acmeplumbing", "facebook") == "https://fb.com/acmeplumbing"
    assert validate_social_url("https://twitter.com/acme", "instagram") is None
    assert validate_social_url("https://www.linkedin.com/company/acme", "linkedin") == "https://www.linkedin.com/company/acme"

    assert parse_compact_count("1.2K followers") == 1200
    assert parse_compact_count("3,450 likes") == 3450
    assert parse_compact_count("2.5M") == 2_500_000

    emails, phones = extract_contact_hints("Contact hello@acme.example or +1 (512) 555-0192 today.")
    assert emails == ["hello@acme.example"]
    assert len(phones) == 1


def test_platform_html_parsers() -> None:
    fb_html = """
    <html><head>
      <meta property="og:title" content="Acme Plumbing | Facebook" />
      <meta property="og:description"
            content="Trusted plumbers since 1998. Email info@acme.example" />
    </head><body>
      <h1>Acme Plumbing</h1>
      <span>Page · Plumbing Service</span>
      <span>1.4K followers · 1,200 likes</span>
      <a href="https://acmeplumbing.example">Website</a>
      <time datetime="2026-12-20">Dec 20</time>
    </body></html>
    """
    fb = parse_facebook_html("https://facebook.com/acmeplumbing", fb_html, extract_posts=True)
    assert fb["name"] == "Acme Plumbing"
    assert fb["followers"] == 1400
    assert fb["likes"] == 1200
    assert fb["category"] == "Plumbing Service"
    assert fb["email"] == "info@acme.example"
    assert fb["website"] == "https://acmeplumbing.example"
    assert fb["latestPostDate"] == "2026-12-20"

    ig_html = """
    <html><head>
      <meta property="og:title"
            content="Acme Plumbing (@acmeplumbing) • Instagram photos and videos" />
      <meta property="og:description"
            content='4.3K Followers, 210 Following, 88 Posts - See Instagram photos: "24/7"' />
    </head><body>
      <div aria-label="Verified"></div>
      <a href="https://acmeplumbing.example">link</a>
    </body></html>
    """
    ig = parse_instagram_html("https://instagram.com/acmeplumbing", ig_html)
    assert ig["handle"] == "@acmeplumbing"
    assert ig["fullName"] == "Acme Plumbing"
    assert ig["followers"] == 4300
    assert ig["following"] == 210
    assert ig["postsCount"] == 88
    assert ig["isVerified"] is True
    assert ig["externalUrl"] == "https://acmeplumbing.example"

    li_html = """
    <html><head>
      <meta property="og:title" content="Sarah Jenkins | LinkedIn" />
      <meta property="og:description" content="Founder at Acme Plumbing" />
    </head><body>
      <h1>Sarah Jenkins</h1>
      <div class="text-body-medium break-words">Owner &amp; Founder at Acme Plumbing</div>
      <div class="text-body-small inline t-black--light break-words">Austin, TX</div>
      <span>11-50 employees · 850 followers</span>
    </body></html>
    """
    li = parse_linkedin_html("https://www.linkedin.com/in/sarah-jenkins", li_html)
    assert li["kind"] == "person"
    assert li["name"] == "Sarah Jenkins"
    assert "Owner" in li["headline"]
    assert li["location"] == "Austin, TX"
    assert li["employees"] == "11-50 employees"
    assert li["followers"] == 850


def test_apply_social_scrape_respects_overwrite_flag() -> None:
    lead = SimpleNamespace(
        email="existing@acme.example",
        email_source="site crawl",
        phone=None,
        phone_source=None,
        website=None,
        decision_maker=None,
        social_enrichment_json=None,
    )
    sr = SocialScrapeResult(
        status="enriched",
        platform="linkedin",
        url="https://linkedin.com/in/sarah",
        data={
            "kind": "person",
            "name": "Sarah Jenkins",
            "email": "sarah@acme.example",
            "phone": "+1 512 555 0148",
            "website": "https://acme.example",
            "scrapedAt": "2026-12-31T08:00:00",
        },
    )
    updated = apply_social_scrape_to_result(
        lead, "linkedin", sr, auto_backfill_contacts=True, overwrite=False  # type: ignore[arg-type]
    )
    assert lead.email == "existing@acme.example"  # preserved
    assert lead.phone == "+1 512 555 0148"
    assert lead.website == "https://acme.example"
    assert lead.decision_maker == "Sarah Jenkins"
    assert "linkedin_profile" in updated
    assert lead.social_enrichment_json["linkedin"]["name"] == "Sarah Jenkins"

    apply_social_scrape_to_result(
        lead, "linkedin", sr, auto_backfill_contacts=True, overwrite=True  # type: ignore[arg-type]
    )
    assert lead.email == "sarah@acme.example"


def test_validate_graph_checks_social_accounts() -> None:
    fb_id = str(uuid.uuid4())
    ig_id = str(uuid.uuid4())
    graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "fb1",
                "type": "facebook_scraper",
                "position": {"x": 0, "y": 100},
                "data": {"socialAccountIds": []},
            },
            {
                "id": "ig1",
                "type": "instagram_scraper",
                "position": {"x": 0, "y": 200},
                "data": {"socialAccountIds": [fb_id]},
            },
            {
                "id": "fb2",
                "type": "facebook_scraper",
                "position": {"x": 0, "y": 300},
                "data": {"socialAccountIds": [fb_id], "skipIfScrapedWithinDays": 30},
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 400}, "data": {}},
        ],
        "edges": [
            {"id": "e1", "source": "s", "target": "fb1"},
            {"id": "e2", "source": "fb1", "target": "ig1"},
            {"id": "e3", "source": "ig1", "target": "fb2"},
            {"id": "e4", "source": "fb2", "target": "end"},
        ],
    }
    res = validate_graph(
        graph,
        {},
        has_lead_set=True,
        owned_social_accounts={fb_id: "facebook", ig_id: "instagram"},
    )
    assert res["valid"] is False
    msgs = [e["message"] for e in res["errors"]]
    assert any("Select at least one Facebook account" in m for m in msgs)
    assert any("does not match Instagram platform" in m for m in msgs)
    assert not any(e["nodeId"] == "fb2" for e in res["errors"])


def test_execute_social_scraper_node_handles_reauth_and_enrichment() -> None:
    now = datetime(2026, 12, 31, 12, 0, 0)
    acc_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    session_enc = encrypt_json(
        {"cookies": [{"name": "c_user", "value": "123", "domain": ".facebook.com", "path": "/"}]}
    )
    account = SimpleNamespace(
        id=acc_id,
        owner_id=owner_id,
        platform="facebook",
        label="FB Research",
        status="connected",
        session_encrypted=session_enc,
        daily_scrape_limit=25,
        min_interval_s=90,
        scraped_today_count=0,
        scraped_today_date=now.date(),
        cooldown_until=None,
        last_scraped_at=None,
        last_error=None,
        updated_at=now,
    )
    db = MagicMock()
    db.get.return_value = account
    db.execute.return_value.scalar_one_or_none.return_value = account
    auto = SimpleNamespace(owner_id=owner_id, rotation_index=0)
    enr = SimpleNamespace(id=uuid.uuid4())
    lead = SimpleNamespace(
        facebook="https://facebook.com/acmeplumbing",
        email=None,
        email_source=None,
        phone=None,
        phone_source=None,
        website=None,
        decision_maker=None,
        social_enrichment_json=None,
    )

    with patch(
        "app.marketing.social_scrapers.scrape_social_profile",
        return_value=SocialScrapeResult(
            status="enriched",
            platform="facebook",
            url="https://facebook.com/acmeplumbing",
            data={"bio": "Local pros", "followers": 500, "scrapedAt": now.isoformat()},
            summary="Scraped Facebook (bio, followers)",
        ),
    ):
        out = execute_social_scraper_node(
            db,
            automation=auto,  # type: ignore[arg-type]
            enrollment=enr,  # type: ignore[arg-type]
            result=lead,  # type: ignore[arg-type]
            node_type="facebook_scraper",
            data={"socialAccountIds": [str(acc_id)]},
            now_utc=now,
        )
    assert out["outcome"] == "enriched"
    assert account.scraped_today_count == 1
    assert lead.social_enrichment_json["facebook"]["followers"] == 500

    # Login wall marks account needs_reauth and pauses enrollment
    account.last_scraped_at = now - timedelta(minutes=10)
    with (
        patch(
            "app.marketing.social_scrapers.scrape_social_profile",
            return_value=SocialScrapeResult(
                status="needs_reauth",
                platform="facebook",
                url="https://facebook.com/acmeplumbing",
                summary="Facebook requested login",
                error="Redirected to /login",
                account_issue="needs_reauth",
            ),
        ),
        patch("app.marketing.social_accounts.send_marketing_alert") as mock_alert,
    ):
        wall_out = execute_social_scraper_node(
            db,
            automation=auto,  # type: ignore[arg-type]
            enrollment=enr,  # type: ignore[arg-type]
            result=lead,  # type: ignore[arg-type]
            node_type="facebook_scraper",
            data={
                "socialAccountIds": [str(acc_id)],
                "skipIfScrapedWithinDays": 0,
                "onSessionError": "pause_wait",
            },
            now_utc=now,
        )
    assert wall_out["outcome"] == "needs_reauth"
    assert wall_out["retry_at"] is not None
    assert account.status == "needs_reauth"
    mock_alert.assert_called_once()
    assert mock_alert.call_args.kwargs["event"] == "account_error"


def test_social_tokens_conditions_and_simulator() -> None:
    lead = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme",
        category="Plumber",
        website=None,
        rating=4.9,
        reviews_count=50,
        decision_maker=None,
        email="a@acme.example",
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
        facebook="https://facebook.com/acme",
        instagram=None,
        linkedin="https://linkedin.com/company/acme",
        twitter=None,
        youtube=None,
        tiktok=None,
        suppressed=False,
        social_enrichment_json={
            "facebook": {"bio": "Family owned", "followers": 920},
            "linkedin": {"headline": "Commercial HVAC", "employees": "11-50 employees"},
        },
    )
    ctx = build_lead_context(lead)  # type: ignore[arg-type]
    assert ctx["fb_bio"] == "Family owned"
    assert ctx["fb_followers"] == "920"
    assert ctx["li_headline"] == "Commercial HVAC"
    assert ctx["li_employees"] == "11-50 employees"

    enr_reauth = SimpleNamespace(node_state_json={"last_node": {"outcome": "needs_reauth"}})
    assert evaluate_condition({"ruleType": "social_needs_reauth"}, enr_reauth, lead) is True  # type: ignore[arg-type]
    assert evaluate_condition({"ruleType": "social_rate_limited"}, enr_reauth, lead) is False  # type: ignore[arg-type]

    auto = SimpleNamespace(
        id=uuid.uuid4(),
        respect_suppression=False,
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "data": {}},
                {
                    "id": "fb",
                    "type": "facebook_scraper",
                    "data": {"label": "FB Scrape", "socialAccountIds": [str(uuid.uuid4())]},
                },
                {
                    "id": "ig",
                    "type": "instagram_scraper",
                    "data": {"label": "IG Scrape", "socialAccountIds": [str(uuid.uuid4())]},
                },
                {
                    "id": "li",
                    "type": "linkedin_scraper",
                    "data": {"label": "LI Scrape", "socialAccountIds": []},
                },
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "fb"},
                {"id": "e2", "source": "fb", "target": "ig"},
                {"id": "e3", "source": "ig", "target": "li"},
            ],
        },
    )
    sim = simulate_workflow(MagicMock(), auto, lead)  # type: ignore[arg-type]
    assert sim["ok"] is True
    actions = {step["nodeId"]: step["action"] for step in sim["trace"]}
    assert actions["fb"] == "would_scrape"
    assert actions["ig"] == "skipped"
    assert actions["li"] == "failed"
