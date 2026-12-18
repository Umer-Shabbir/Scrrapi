"""Tests for Lead Enrichment modules, free-first enrichment funnel nodes, and API keys."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_app_db, get_current_user
from app.core.lead_identity import compute_dedupe_key
from app.db.base import AppBase
from app.db.models.job import Job
from app.db.models.lead_set import LeadSet, LeadSetMember
from app.db.models.marketing import Automation, AutomationEnrollment
from app.db.models.result import Result
from app.db.models.user import User
from app.main import app
from app.marketing.engine import run_automation_batch
from app.marketing.enrichment.data_clean import (
    apply_clean_data,
    clean_business_name,
    clean_phone,
)
from app.marketing.enrichment.pattern_verify import (
    generate_email_patterns,
    infer_and_verify_email,
)
from app.marketing.enrichment.registries import choose_registry, lookup_nppes
from app.marketing.enrichment.site_audit import audit_website
from app.marketing.enrichment.xray_search import (
    build_xray_query,
    parse_linkedin_snippet,
    search_decision_maker,
)
from app.marketing.graph import validate_graph
from app.marketing.simulator import simulate_workflow
from app.marketing.time_utils import utc_now


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AppBase.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


@pytest.fixture()
def user(db_session: Session) -> User:
    u = User(id=uuid.uuid4(), email="enrich@local.test", password_hash="x", role="owner")
    db_session.add(u)
    db_session.commit()
    return u


@pytest.fixture()
def client(db_session: Session, user: User):
    app.dependency_overrides[get_app_db] = lambda: (yield db_session)
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _make_lead(db: Session, user: User, ls: LeadSet, **kw) -> Result:
    job = db.execute(select(Job).where(Job.created_by == user.id)).scalars().first()
    if job is None:
        job = Job(id=uuid.uuid4(), source="google", status="done", created_by=user.id)
        db.add(job)
        db.flush()
    res = Result(
        id=uuid.uuid4(),
        job_id=job.id,
        name=kw.pop("name", "Acme Dental LLC"),
        email=kw.pop("email", "info@acmedental.example"),
        website=kw.pop("website", "http://acmedental.example"),
        city=kw.pop("city", "austin"),
        state=kw.pop("state", "TX"),
        country=kw.pop("country", "US"),
        category=kw.pop("category", "Dentist"),
        phone=kw.pop("phone", "5125550199"),
        scraped_at=utc_now(),
        **kw,
    )
    db.add(res)
    db.flush()
    db.add(
        LeadSetMember(
            id=uuid.uuid4(),
            lead_set_id=ls.id,
            result_id=res.id,
            dedupe_key=compute_dedupe_key(res),
        )
    )
    db.commit()
    return res


def test_clean_data_helpers() -> None:
    assert clean_business_name("Acme Plumbing, LLC | 24/7 Service") == "Acme Plumbing"
    assert clean_phone("5125550199") == "+1 (512) 555-0199"
    res = Result(
        id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        name="Bright Smile Dental Inc.",
        city="dallas",
        website="example.com/about/",
        phone="2145550100",
    )
    changed = apply_clean_data(res)
    assert set(changed) == {"name", "city", "website", "phone"}
    assert res.name == "Bright Smile Dental"
    assert res.city == "Dallas"
    assert res.website == "https://example.com/about"


def test_registry_selection_and_nppes_parsing() -> None:
    assert choose_registry(mode="auto", country="GB", category="Plumber") == "companies_house"
    assert choose_registry(mode="auto", country="US", category="Dentist") == "nppes"
    assert choose_registry(mode="auto", country="CA", category="Roofer") == "opencorporates"

    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = {
        "results": [
            {
                "number": "1234567890",
                "basic": {
                    "authorized_official_first_name": "SARAH",
                    "authorized_official_last_name": "JENKINS",
                    "authorized_official_title_or_position": "OWNER",
                    "authorized_official_telephone_number": "512-555-0144",
                },
            }
        ]
    }
    mock_client = MagicMock()
    mock_client.get.return_value = mock_resp
    out = lookup_nppes(business_name="Acme Dental", city="Austin", state="TX", client=mock_client)
    assert out.found is True
    assert out.decision_maker == "Sarah Jenkins, Owner"
    assert out.phone == "512-555-0144"


def test_xray_query_and_snippet_parsing() -> None:
    q = build_xray_query("Acme Plumbing", city="Austin")
    assert '"Acme Plumbing"' in q and "site:linkedin.com/in" in q

    dm, url = parse_linkedin_snippet(
        "Sarah Jenkins - Owner at Acme Plumbing | LinkedIn",
        "https://www.linkedin.com/in/sarah-jenkins-123/?trk=public",
    )
    assert dm == "Sarah Jenkins, Owner at Acme Plumbing"
    assert url == "https://www.linkedin.com/in/sarah-jenkins-123/"

    mock_resp = MagicMock(status_code=200)
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {
        "organic": [
            {
                "title": "John Doe - Founder | LinkedIn",
                "link": "https://linkedin.com/in/johndoe",
            }
        ]
    }
    mock_client = MagicMock()
    mock_client.post.return_value = mock_resp
    res = search_decision_maker(
        business_name="Acme",
        city="Austin",
        provider="serper",
        api_keys={"serper": "test-key"},
        client=mock_client,
    )
    assert res.found is True
    assert res.decision_maker == "John Doe, Founder"


def test_pattern_inference_and_verification() -> None:
    cands = generate_email_patterns("Dr. Sarah Jenkins, Owner", "https://www.acme.example")
    assert cands[0] == "sarah@acme.example"
    assert "sarah.jenkins@acme.example" in cands

    mock_resp1 = MagicMock(status_code=200)
    mock_resp1.raise_for_status = MagicMock()
    mock_resp1.json.return_value = {"result": "invalid"}

    mock_resp2 = MagicMock(status_code=200)
    mock_resp2.raise_for_status = MagicMock()
    mock_resp2.json.return_value = {"result": "ok"}

    mock_client = MagicMock()
    mock_client.get.side_effect = [mock_resp1, mock_resp2]
    with patch("app.marketing.enrichment.pattern_verify.has_mx_record", return_value=True):
        res = infer_and_verify_email(
            decision_maker="Sarah Jenkins",
            domain="acme.example",
            provider="millionverifier",
            api_keys={"millionverifier": "mv-key"},
            client=mock_client,
        )
    assert res.found is True
    assert res.email == "sarah.jenkins@acme.example"
    assert res.status == "valid"
    assert res.tested_count == 2


def test_site_audit_detects_missing_ssl_viewport_and_pixels() -> None:
    mock_resp = MagicMock(url="http://old-site.example/", text="<html><body>Hello</body></html>")
    mock_client = MagicMock()
    mock_client.get.return_value = mock_resp
    res = audit_website("old-site.example", client=mock_client)
    assert res.ok is True
    assert res.has_ssl is False
    assert "no-ssl" in res.tags
    assert "not-mobile-friendly" in res.tags
    assert "no-analytics" in res.tags


def test_free_first_enrichment_funnel_end_to_end(db_session: Session, user: User) -> None:
    src_set = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Raw Scrapes")
    ready_set = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Ready for Outreach")
    db_session.add_all([src_set, ready_set])
    db_session.commit()
    lead = _make_lead(db_session, user, src_set)

    graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {"id": "clean", "type": "clean_data", "position": {"x": 0, "y": 80}, "data": {}},
            {
                "id": "gen",
                "type": "check_generic_email",
                "position": {"x": 0, "y": 160},
                "data": {},
            },
            {
                "id": "reg",
                "type": "registry_lookup",
                "position": {"x": -100, "y": 240},
                "data": {"registry": "auto"},
            },
            {
                "id": "pat",
                "type": "pattern_verify",
                "position": {"x": -100, "y": 320},
                "data": {"provider": "mx_only"},
            },
            {
                "id": "mv",
                "type": "move_to_lead_set",
                "position": {"x": 0, "y": 400},
                "data": {"targetLeadSetId": str(ready_set.id)},
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 480}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s", "target": "clean"},
            {"id": "2", "source": "clean", "target": "gen"},
            {"id": "3", "source": "gen", "target": "reg", "sourceHandle": "generic"},
            {"id": "4", "source": "reg", "target": "pat"},
            {"id": "5", "source": "pat", "target": "mv"},
            {"id": "6", "source": "gen", "target": "mv", "sourceHandle": "personal"},
            {"id": "7", "source": "mv", "target": "end"},
        ],
    }

    val = validate_graph(graph, {}, has_lead_set=True)
    assert val["valid"] is True

    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Free-First Enrichment",
        lead_set_id=src_set.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    fake_reg = MagicMock(
        found=True,
        decision_maker="Sarah Jenkins, Owner",
        phone=None,
        summary="NPPES match: Sarah Jenkins, Owner",
    )
    with (
        patch("app.marketing.enrichment.runner.lookup_registry", return_value=fake_reg),
        patch("app.marketing.enrichment.pattern_verify.has_mx_record", return_value=True),
    ):
        run_automation_batch(db_session, auto, now_utc=utc_now())

    db_session.refresh(lead)
    assert lead.name == "Acme Dental"
    assert lead.city == "Austin"
    assert lead.decision_maker == "Sarah Jenkins, Owner"
    assert lead.email.startswith("sarah@acmedental.example")
    # Automatically copied into Ready for Outreach Lead Set
    members = db_session.execute(
        select(LeadSetMember).where(LeadSetMember.lead_set_id == ready_set.id)
    ).scalars().all()
    assert len(members) == 1
    enr = db_session.execute(
        select(AutomationEnrollment).where(AutomationEnrollment.result_id == lead.id)
    ).scalar_one()
    assert enr.status == "completed"

    sim = simulate_workflow(db_session, auto, lead)
    assert sim["ok"] is True


def test_enrichment_keys_api_masks_secrets(client: TestClient) -> None:
    put_resp = client.put(
        "/api/marketing/enrichment-keys",
        json={
            "serperApiKey": "serper-secret-999999",
            "millionverifierApiKey": "mv-secret-123456",
        },
    )
    assert put_resp.status_code == 200
    body = put_resp.json()
    assert body["keys"]["serperApiKey"]["configured"] is True
    assert "serper-secret-999999" not in str(body)
    assert body["keys"]["serperApiKey"]["masked"].endswith("999")

    get_resp = client.get("/api/marketing/enrichment-keys")
    assert get_resp.status_code == 200
    assert get_resp.json()["keys"]["millionverifierApiKey"]["configured"] is True
