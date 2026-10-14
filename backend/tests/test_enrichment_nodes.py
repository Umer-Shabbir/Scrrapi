"""Tests for Lead Enrichment modules, free-first enrichment funnel nodes, and API keys."""

from __future__ import annotations

import socket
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
    clean_city,
    clean_emails,
    clean_phone,
    clean_phones,
    clean_website,
)
from app.marketing.enrichment.pattern_verify import (
    generate_email_patterns,
    infer_and_verify_email,
)
from app.marketing.enrichment.registries import (
    choose_registry,
    lookup_au_abn,
    lookup_companies_house,
    lookup_denmark_cvr,
    lookup_france_rne,
    lookup_gleif,
    lookup_norway_brreg,
    lookup_nppes,
    lookup_nz_nzbn,
    lookup_opencorporates,
    lookup_propublica_nonprofit,
)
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
    assert clean_business_name("Smith &amp; Sons, P.C. LLC\u200b") == "Smith & Sons"
    assert clean_business_name("ACME HVAC LLC") == "Acme HVAC"
    assert clean_business_name("O'BRIEN'S ROOFING INC.") == "O'Brien's Roofing"
    # Preserves real brand words and mixed-case names
    assert clean_business_name("The Flooring Company") == "The Flooring Company"
    assert clean_business_name("Apex Group") == "Apex Group"
    assert clean_business_name("iPhone Repair LLC") == "iPhone Repair"

    assert clean_city("mcallen,") == "McAllen"
    assert clean_city("O'FALLON") == "O'Fallon"
    assert clean_city("port of spain") == "Port of Spain"
    assert clean_city("n/a") is None

    assert (
        clean_website("http://Example.COM:80//about/?utm_source=gmb&fbclid=123&store=4#top")
        == "http://example.com/about?store=4"
    )
    assert clean_website("mailto:info@acme.com") is None
    assert clean_website("javascript:alert(1)") is None
    assert clean_website("N/A") is None

    assert clean_phone("5125550199") == "+1 (512) 555-0199"
    # Preserves and deduplicates multiple numbers; country-aware for non-US
    assert (
        clean_phones("(512) 555-0199, 512-555-0199, 512-555-0144 ext. 12", country="US")
        == "+1 (512) 555-0199, +1 (512) 555-0144 x12"
    )
    assert clean_phones("02079460958", country="GB") == "+02079460958"
    assert clean_phones("000-000-0000, n/a") is None

    assert (
        clean_emails(
            "mailto:INFO@Acme.Example?subject=Hi, info@acme.example, logo@2x.png, "
            "example@example.com, <Sales@Acme.Example>."
        )
        == "info@acme.example, sales@acme.example"
    )

    res = Result(
        id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        name="Bright Smile Dental Inc.",
        city="dallas",
        website="example.com/about/?utm_medium=cpc",
        phone="2145550100, 2145550199",
        mobile_phone="(214) 555-0177",
        email="INFO@BrightSmile.Example, info@brightsmile.example",
        country="US",
    )
    changed = apply_clean_data(res)
    assert set(changed) == {"name", "city", "website", "phone", "mobile_phone", "email"}
    assert res.name == "Bright Smile Dental"
    assert res.city == "Dallas"
    assert res.website == "https://example.com/about"
    assert res.phone == "+1 (214) 555-0100, +1 (214) 555-0199"
    assert res.mobile_phone == "+1 (214) 555-0177"
    assert res.email == "info@brightsmile.example"
    # Strictly idempotent on second pass
    assert apply_clean_data(res) == []


def test_clean_data_runner_outcomes_and_simulator(db_session: Session, user: User) -> None:
    from app.marketing.enrichment.runner import execute_enrichment_node

    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Clean Test")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(
        db_session,
        user,
        ls,
        name="ACME DENTAL LLC | Best Dentist",
        email="INFO@AcmeDental.Example, info@acmedental.example",
        city="austin,",
        website="acmedental.example/?utm_source=maps",
        phone="5125550100, 5125550199",
    )
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Clean Node Test",
        lead_set_id=ls.id,
        status="draft",
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {"id": "c", "type": "clean_data", "position": {"x": 0, "y": 100}, "data": {}},
            ],
            "edges": [{"id": "e1", "source": "s", "target": "c"}],
        },
    )
    db_session.add(auto)
    db_session.commit()

    # Simulator previews exact changes without mutating lead
    sim = simulate_workflow(db_session, auto, lead)
    assert sim["ok"] is True
    clean_step = next(t for t in sim["trace"] if t["nodeId"] == "c")
    assert "Would normalize:" in clean_step["summary"]
    assert lead.name == "ACME DENTAL LLC | Best Dentist"

    # All toggles off -> skipped
    outcome, summary, _branch = execute_enrichment_node(
        db_session,
        automation=auto,
        result=lead,
        node_type="clean_data",
        data={
            "stripLegalSuffixes": False,
            "titleCaseCity": False,
            "normalizeWebsite": False,
            "normalizePhones": False,
            "normalizeEmails": False,
        },
    )
    assert outcome == "skipped"
    assert "No cleaning rules enabled" in summary

    # First active pass -> enriched
    outcome1, _s1, _b1 = execute_enrichment_node(
        db_session, automation=auto, result=lead, node_type="clean_data", data={}
    )
    assert outcome1 == "enriched"
    assert lead.phone == "+1 (512) 555-0100, +1 (512) 555-0199"
    assert lead.email == "info@acmedental.example"

    # Second active pass -> skipped (idempotent)
    outcome2, summary2, _b2 = execute_enrichment_node(
        db_session, automation=auto, result=lead, node_type="clean_data", data={}
    )
    assert outcome2 == "skipped"
    assert summary2 == "Fields already clean"


def test_find_website_runner_protects_blocked_replaces_directory_and_falls_back(
    db_session: Session, user: User
) -> None:
    from app.marketing.enrichment.runner import execute_enrichment_node

    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Web Test")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(db_session, user, ls, website="https://protected.example")
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Find Web Test",
        lead_set_id=ls.id,
        status="draft",
        graph_json={"nodes": [], "edges": []},
    )
    db_session.add(auto)
    db_session.commit()

    # 1) Existing website returns 403 (WAF/Cloudflare) -> kept untouched, never overwritten
    with (
        patch(
            "app.marketing.enrichment.runner.verify_website_detailed",
            return_value=(None, "blocked"),
        ),
        patch("app.marketing.enrichment.runner.search_website_on_startpage") as search_mock,
    ):
        outcome, summary, _ = execute_enrichment_node(
            db_session, automation=auto, result=lead, node_type="find_website", data={}
        )
    assert outcome == "skipped"
    assert "Kept existing website" in summary
    assert lead.website == "https://protected.example"
    search_mock.assert_not_called()

    # 2) Existing URL is a directory page -> searches Startpage, then Search API fallback
    lead.website = "https://www.facebook.com/acmedental"
    with (
        patch(
            "app.marketing.enrichment.runner.search_website_on_startpage",
            return_value=None,
        ),
        patch(
            "app.marketing.enrichment.runner.search_website_via_api",
            return_value=("https://acmedental.example/?utm_source=serper", "serper"),
        ),
    ):
        outcome, summary, _ = execute_enrichment_node(
            db_session, automation=auto, result=lead, node_type="find_website", data={}
        )
    assert outcome == "enriched"
    assert "serper" in summary
    assert lead.website == "https://acmedental.example"

    # 3) Already verified & clean -> skipped (unchanged)
    with patch(
        "app.marketing.enrichment.runner.verify_website_detailed",
        return_value=("https://acmedental.example/", "ok"),
    ):
        outcome, summary, _ = execute_enrichment_node(
            db_session, automation=auto, result=lead, node_type="find_website", data={}
        )
    assert outcome == "skipped"
    assert "already verified" in summary.lower()


def test_deep_crawl_runner_dedupes_skips_directories_and_validates_max_pages(
    db_session: Session, user: User
) -> None:
    from app.marketing.enrichment.runner import execute_enrichment_node
    from app.scraping.common.site_crawler import SiteContacts

    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Crawl Test")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(
        db_session,
        user,
        ls,
        website="https://www.yelp.com/biz/acme",
        email="info@acme.example",
        phone="+1 (512) 555-0100",
    )
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Deep Crawl Test",
        lead_set_id=ls.id,
        status="draft",
        graph_json={"nodes": [], "edges": []},
    )
    db_session.add(auto)
    db_session.commit()

    # 1) Directory URL skipped cleanly without crawling Yelp
    with patch("app.marketing.enrichment.runner.crawl_site") as crawl_mock:
        outcome, summary, _ = execute_enrichment_node(
            db_session, automation=auto, result=lead, node_type="deep_crawl", data={}
        )
    assert outcome == "skipped"
    assert "directory/social" in summary.lower()
    crawl_mock.assert_not_called()

    # 2) Same contacts already present -> skipped (no false "enriched")
    lead.website = "acme.example"
    same_contacts = SiteContacts(
        emails=["info@acme.example"],
        phones=["+1 (512) 555-0100"],
        pages_crawled=3,
    )
    with patch("app.marketing.enrichment.runner.crawl_site", return_value=same_contacts):
        outcome, summary, _ = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="deep_crawl",
            data={"maxPages": "bad"},
        )
    assert outcome == "skipped"
    assert "no new contacts" in summary.lower()

    # 3) New phone + email discovered -> enriched and sets phone_source
    lead.phone_source = None
    new_contacts = SiteContacts(
        emails=["owner@acme.example"],
        phones=["+1 (512) 555-0199"],
        pages_crawled=4,
    )
    with patch("app.marketing.enrichment.runner.crawl_site", return_value=new_contacts):
        outcome, summary, _ = execute_enrichment_node(
            db_session, automation=auto, result=lead, node_type="deep_crawl", data={}
        )
    assert outcome == "enriched"
    assert lead.phone_source == "site crawl"
    assert "owner@acme.example" in (lead.email or "")

    # 4) Graph validation catches out-of-range maxPages
    bad_graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "dc",
                "type": "deep_crawl",
                "position": {"x": 0, "y": 100},
                "data": {"maxPages": 99},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "dc"}],
    }
    val = validate_graph(bad_graph, {}, has_lead_set=True)
    assert val["valid"] is False
    assert any("Max pages" in (e["message"] or "") for e in val["errors"])


def test_check_generic_email_hardening_and_promotion(db_session: Session, user: User) -> None:
    from app.marketing.enrichment.runner import execute_enrichment_node
    from app.scraping.common.generic_email import find_personal_email, is_generic_email

    # Malformed addresses must never be treated as personal
    assert is_generic_email("sarah@") is True
    assert is_generic_email("mailto:info@acme.example") is True
    # +subaddress tags and trailing digits on role prefixes
    assert is_generic_email("info+website@acme.example") is True
    assert is_generic_email("sales24@acme.example") is True
    assert is_generic_email("info2.austin@acme.example") is True
    assert is_generic_email("appointments@acme.example") is True
    assert is_generic_email("dispatch@acme.example") is True
    assert is_generic_email("quotes@acme.example") is True
    assert is_generic_email("hi@acme.example") is True
    # Exact-only short prefixes must not misclassify personal addresses
    assert is_generic_email("hi.patel@acme.example") is False
    assert is_generic_email("it.smith@acme.example") is False
    assert is_generic_email("sarah.sales@acme.example") is False

    # Multi-email CSV: finds personal address even when info@ is listed first
    assert (
        find_personal_email("info@acme.example, sarah@acme.example") == "sarah@acme.example"
    )

    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Gen Test")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(
        db_session,
        user,
        ls,
        email="info@acme.example, sarah@acme.example",
    )
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Check Generic Test",
        lead_set_id=ls.id,
        status="draft",
        graph_json={"nodes": [], "edges": []},
    )
    db_session.add(auto)
    db_session.commit()

    # primary_only sees info@ -> generic branch, does not reorder
    outcome, _summary, branch = execute_enrichment_node(
        db_session,
        automation=auto,
        result=lead,
        node_type="check_generic_email",
        data={"checkMode": "primary_only"},
    )
    assert outcome == "branched_generic"
    assert branch == "generic"
    assert lead.email == "info@acme.example, sarah@acme.example"

    # Default any_personal sees sarah@ -> personal branch and promotes sarah@ first
    outcome, summary, branch = execute_enrichment_node(
        db_session,
        automation=auto,
        result=lead,
        node_type="check_generic_email",
        data={"checkMode": "any_personal", "promotePersonalEmail": True},
    )
    assert outcome == "branched_personal"
    assert branch == "personal"
    assert "promoted" in summary.lower()
    assert lead.email == "sarah@acme.example, info@acme.example"

    # Graph validation warns when check_generic_email has no outgoing branches
    warn_graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {"id": "g", "type": "check_generic_email", "position": {"x": 0, "y": 100}, "data": {}},
        ],
        "edges": [{"id": "e1", "source": "s", "target": "g"}],
    }
    val = validate_graph(warn_graph, {}, has_lead_set=True)
    assert any("Check Generic" in (w["message"] or "") for w in val["warnings"])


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

    # Full state name is normalized to 2-letter code, and best name match wins over results[0]
    mock_resp_multi = MagicMock(status_code=200)
    mock_resp_multi.json.return_value = {
        "results": [
            {
                "number": "111",
                "basic": {
                    "organization_name": "UNRELATED HOLDINGS INC",
                    "authorized_official_first_name": "WRONG",
                    "authorized_official_last_name": "PERSON",
                },
            },
            {
                "number": "222",
                "basic": {
                    "organization_name": "ACME DENTAL LLC",
                    "authorized_official_first_name": "MARIA",
                    "authorized_official_last_name": "LOPEZ",
                    "authorized_official_title_or_position": "OWNER",
                },
            },
        ]
    }
    mc2 = MagicMock()
    mc2.get.return_value = mock_resp_multi
    out2 = lookup_nppes(business_name="Acme Dental", city="Austin", state="Texas", client=mc2)
    assert out2.found is True
    assert out2.decision_maker == "Maria Lopez, Owner"
    assert mc2.get.call_args.kwargs["params"]["state"] == "TX"

    # Companies House: prefers active company, skips resigned & corporate officers
    ch_search = MagicMock(status_code=200)
    ch_search.json.return_value = {
        "items": [
            {"title": "ACME PLUMBING LTD", "company_number": "DISS", "company_status": "dissolved"},
            {"title": "ACME PLUMBING LTD", "company_number": "ACTIVE1", "company_status": "active"},
        ]
    }
    ch_officers = MagicMock(status_code=200)
    ch_officers.json.return_value = {
        "items": [
            {"name": "FORMER, Bob", "officer_role": "director", "resigned_on": "2020-01-01"},
            {"name": "CORP SECRETARIAL LTD", "officer_role": "corporate-secretary"},
            {"name": "PATEL, Priya", "officer_role": "director"},
        ]
    }
    mc_ch = MagicMock()
    mc_ch.get.side_effect = [ch_search, ch_officers]
    out_ch = lookup_companies_house(business_name="Acme Plumbing", api_key="k", client=mc_ch)
    assert out_ch.found is True
    assert out_ch.company_number == "ACTIVE1"
    assert out_ch.decision_maker == "Priya Patel, Director"

    # OpenCorporates: filters out corporate registered agents & normalizes jurisdiction
    oc_resp = MagicMock(status_code=200)
    oc_resp.json.return_value = {
        "results": {
            "companies": [
                {
                    "company": {
                        "name": "ACME ROOFING LLC",
                        "company_number": "OC1",
                        "inactive": False,
                        "agent_name": "CT Corporation System",
                        "officers": [],
                    }
                }
            ]
        }
    }
    mc_oc = MagicMock()
    mc_oc.get.return_value = oc_resp
    out_oc = lookup_opencorporates(
        business_name="Acme Roofing", country="United States", state="Texas", client=mc_oc
    )
    assert out_oc.found is False
    assert mc_oc.get.call_args.kwargs["params"]["jurisdiction_code"] == "us_tx"

    # Graph validation rejects unknown registry mode
    bad_reg = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "r",
                "type": "registry_lookup",
                "position": {"x": 0, "y": 100},
                "data": {"registry": "bogus"},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "r"}],
    }
    val = validate_graph(bad_reg, {}, has_lead_set=True)
    assert val["valid"] is False


def test_new_public_registries_and_auto_routing() -> None:
    # Auto-routing across all new countries/verticals
    assert choose_registry(mode="auto", country="FR", category="Bakery") == "france_rne"
    assert choose_registry(mode="auto", country="Norway", category="Plumber") == "norway_brreg"
    assert choose_registry(mode="auto", country="DK", category="Cafe") == "denmark_cvr"
    assert (
        choose_registry(mode="auto", country="US", category="Nonprofit Foundation")
        == "propublica_nonprofit"
    )
    assert (
        choose_registry(mode="auto", country="NZ", category="Plumber", nzbn_api_key="k")
        == "nz_nzbn"
    )
    assert (
        choose_registry(mode="auto", country="AU", category="Electrician", abr_guid="g")
        == "au_abn"
    )

    # France RNE: skips corporate & protected officers, picks individual dirigeant
    fr_resp = MagicMock(status_code=200)
    fr_resp.json.return_value = {
        "results": [
            {
                "siren": "123456789",
                "nom_complet": "BOULANGERIE DUPONT",
                "etat_administratif": "A",
                "dirigeants": [
                    {"type_dirigeant": "personne morale", "denomination": "HOLDING SAS"},
                    {"type_dirigeant": "personne physique", "nom": "[PROTÉGÉ]", "prenoms": "X"},
                    {
                        "type_dirigeant": "personne physique",
                        "nom": "DUPONT",
                        "prenoms": "MARIE CLAIRE",
                        "qualite": "Président",
                    },
                ],
            }
        ]
    }
    mc_fr = MagicMock()
    mc_fr.get.return_value = fr_resp
    out_fr = lookup_france_rne(business_name="Boulangerie Dupont", city="Paris", client=mc_fr)
    assert out_fr.found is True
    assert out_fr.company_number == "123456789"
    assert out_fr.decision_maker == "Marie Dupont, Président"

    # Norway Brreg: skips resigned & corporate, prioritizes DAGL (CEO)
    no_search = MagicMock(status_code=200)
    no_search.json.return_value = {
        "_embedded": {
            "enheter": [{"navn": "Fjord Tech AS", "organisasjonsnummer": "999888777"}]
        }
    }
    no_roles = MagicMock(status_code=200)
    no_roles.json.return_value = {
        "rollegrupper": [
            {
                "type": {"kode": "DAGL"},
                "roller": [
                    {
                        "fratraadt": True,
                        "type": {"kode": "DAGL", "beskrivelse": "Daglig leder"},
                        "person": {"navn": {"fornavn": "Old", "etternavn": "CEO"}},
                    },
                    {
                        "fratraadt": False,
                        "type": {"kode": "DAGL", "beskrivelse": "Daglig leder"},
                        "person": {"navn": {"fornavn": "OLA", "etternavn": "NORDMANN"}},
                    },
                ],
            }
        ]
    }
    mc_no = MagicMock()
    mc_no.get.side_effect = [no_search, no_roles]
    out_no = lookup_norway_brreg(business_name="Fjord Tech", client=mc_no)
    assert out_no.found is True
    assert out_no.company_number == "999888777"
    assert out_no.decision_maker == "Ola Nordmann, Daglig Leder"

    # Denmark CVR: extracts owner + phone + email when not protected
    dk_resp = MagicMock(status_code=200)
    dk_resp.json.return_value = {
        "vat": 30829689,
        "name": "Nordic Design ApS",
        "protected": False,
        "phone": "33112233",
        "email": "kontakt@nordic.dk",
        "owners": [{"name": "Mads Jensen", "type": "Director"}],
    }
    mc_dk = MagicMock()
    mc_dk.get.return_value = dk_resp
    out_dk = lookup_denmark_cvr(business_name="Nordic Design", client=mc_dk)
    assert out_dk.found is True
    assert out_dk.decision_maker == "Mads Jensen, Director"
    assert out_dk.phone == "33112233"
    assert out_dk.email == "kontakt@nordic.dk"

    # US Nonprofits (ProPublica): parses EIN and care-of contact
    pp_search = MagicMock(status_code=200)
    pp_search.json.return_value = {
        "organizations": [{"ein": 123456789, "name": "AUSTIN FOOD BANK"}]
    }
    pp_detail = MagicMock(status_code=200)
    pp_detail.json.return_value = {
        "organization": {"ein": 123456789, "careof": "% JANE SMITH"}
    }
    mc_pp = MagicMock()
    mc_pp.get.side_effect = [pp_search, pp_detail]
    out_pp = lookup_propublica_nonprofit(business_name="Austin Food Bank", state="TX", client=mc_pp)
    assert out_pp.found is True
    assert out_pp.decision_maker == "Jane Smith"
    assert out_pp.company_number == "123456789"

    # New Zealand NZBN v5: skips ended roles
    nz_search = MagicMock(status_code=200)
    nz_search.json.return_value = {
        "items": [
            {
                "nzbn": "9429000000001",
                "entityName": "Kiwi Solar Ltd",
                "entityStatusCode": "REGISTERED",
            }
        ]
    }
    nz_detail = MagicMock(status_code=200)
    nz_detail.json.return_value = {
        "roles": [
            {
                "roleType": "Director",
                "endDate": "2020-01-01",
                "rolePerson": {"firstName": "Former", "lastName": "Dir"},
            },
            {
                "roleType": "Director",
                "rolePerson": {"firstName": "Aroha", "lastName": "Brown"},
            },
        ]
    }
    mc_nz = MagicMock()
    mc_nz.get.side_effect = [nz_search, nz_detail]
    out_nz = lookup_nz_nzbn(business_name="Kiwi Solar", api_key="nz-k", client=mc_nz)
    assert out_nz.found is True
    assert out_nz.decision_maker == "Aroha Brown, Director"

    # Australia ABN: strips JSONP wrapper and returns ABN
    au_resp = MagicMock(status_code=200)
    au_resp.text = (
        'cb({"Names":[{"Abn":"51824753556","Name":"SYDNEY ROOFING PTY LTD",'
        '"IsCurrent":true,"State":"NSW"}]})'
    )
    mc_au = MagicMock()
    mc_au.get.return_value = au_resp
    out_au = lookup_au_abn(business_name="Sydney Roofing", state="NSW", guid="g1", client=mc_au)
    assert out_au.company_number == "51824753556"
    assert "Sydney Roofing" in out_au.summary.title()

    # GLEIF Global LEI: verifies active entity ID
    gl_resp = MagicMock(status_code=200)
    gl_resp.json.return_value = {
        "data": [
            {
                "attributes": {
                    "lei": "529900T8BM49AURSDO55",
                    "entity": {"status": "ACTIVE", "legalName": {"name": "Global Corp"}},
                }
            }
        ]
    }
    mc_gl = MagicMock()
    mc_gl.get.return_value = gl_resp
    out_gl = lookup_gleif(business_name="Global Corp", country="DE", client=mc_gl)
    assert out_gl.company_number == "529900T8BM49AURSDO55"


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

    # Sanitizes quotes/taglines & supports comma-separated titles
    q2 = build_xray_query('Joe "The Pro" Plumbing | 24/7', city="Austin", titles="owner, ceo")
    assert '"' not in q2.split("(")[0].strip('"') or q2.startswith('"Joe The Pro Plumbing"')
    assert "(owner OR ceo)" in q2
    assert build_xray_query("", city="Austin") == ""

    # Rejects non-person company titles & LinkedIn /in/dir/ pages
    assert parse_linkedin_snippet(
        "Acme Plumbing - Plumbing Services | LinkedIn",
        "https://linkedin.com/in/acme-plumbing",
    ) == (None, None)
    assert parse_linkedin_snippet(
        "Sarah Jenkins - Owner | LinkedIn",
        "https://www.linkedin.com/in/dir/sarah-jenkins",
    ) == (None, None)

    # Ranks current Owner at matching business ahead of Former Owner
    mock_ranked = MagicMock(status_code=200)
    mock_ranked.raise_for_status = MagicMock()
    mock_ranked.json.return_value = {
        "organic": [
            {
                "title": "Old Guy - Former Owner at Acme Plumbing | LinkedIn",
                "link": "https://linkedin.com/in/oldguy",
                "snippet": "Former owner of Acme Plumbing.",
            },
            {
                "title": "Jane Real - Owner at Acme Plumbing | LinkedIn",
                "link": "https://linkedin.com/in/janereal",
                "snippet": "Current owner of Acme Plumbing in Austin TX.",
            },
        ]
    }
    mc_rank = MagicMock()
    mc_rank.post.return_value = mock_ranked
    res_rank = search_decision_maker(
        business_name="Acme Plumbing",
        city="Austin",
        provider="serper",
        api_keys={"serper": "k"},
        client=mc_rank,
    )
    assert res_rank.found is True
    assert res_rank.decision_maker == "Jane Real, Owner at Acme Plumbing"

    # Auto mode falls back to Brave when Serper errors out
    brave_resp = MagicMock(status_code=200)
    brave_resp.raise_for_status = MagicMock()
    brave_resp.json.return_value = {
        "web": {
            "results": [
                {
                    "title": "Alex Rivera - Founder | LinkedIn",
                    "url": "https://www.linkedin.com/in/alexrivera",
                    "description": "Founder of Acme Plumbing.",
                }
            ]
        }
    }
    mc_fb = MagicMock()
    mc_fb.post.side_effect = RuntimeError("429 quota")
    mc_fb.get.return_value = brave_resp
    res_fb = search_decision_maker(
        business_name="Acme Plumbing",
        city="Austin",
        provider="auto",
        api_keys={"serper": "s-k", "brave": "b-k"},
        client=mc_fb,
    )
    assert res_fb.found is True
    assert res_fb.provider == "brave"
    assert res_fb.decision_maker == "Alex Rivera, Founder"

    # Graph validation rejects unknown X-Ray provider
    bad_xray = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "x",
                "type": "xray_lookup",
                "position": {"x": 0, "y": 100},
                "data": {"provider": "duckduck"},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "x"}],
    }
    assert validate_graph(bad_xray, {}, has_lead_set=True)["valid"] is False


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

    # Rejects free webmail & directory domains (never infer sarah@gmail.com!)
    assert generate_email_patterns("Sarah Jenkins", "gmail.com") == []
    assert generate_email_patterns("Sarah Jenkins", "https://www.facebook.com/acme") == []
    # Strips stacked honorifics, suffixes, and rejects role words as first names
    assert generate_email_patterns("Dr. Rev. Sarah Jenkins Jr. DDS", "acme.example")[0] == (
        "sarah@acme.example"
    )
    assert generate_email_patterns("Owner - Sarah Jenkins", "acme.example") == []
    assert generate_email_patterns("Sarah Jenkins", "https://www.acme.example:443/about")[0] == (
        "sarah@acme.example"
    )

    # Short-circuits immediately on first catch_all response to save credits
    ca_resp = MagicMock(status_code=200)
    ca_resp.raise_for_status = MagicMock()
    ca_resp.json.return_value = {"result": "catch_all"}
    mc_ca = MagicMock()
    mc_ca.get.return_value = ca_resp
    with patch("app.marketing.enrichment.pattern_verify.has_mx_record", return_value=True):
        ca_res = infer_and_verify_email(
            decision_maker="Sarah Jenkins",
            domain="acme.example",
            provider="millionverifier",
            api_keys={"millionverifier": "mv-key"},
            max_candidates=5,
            client=mc_ca,
        )
    assert ca_res.found is False
    assert ca_res.status == "catch_all"
    assert ca_res.tested_count == 1
    assert mc_ca.get.call_count == 1

    # Auto mode falls back to ZeroBounce if MillionVerifier errors
    zb_resp = MagicMock(status_code=200)
    zb_resp.raise_for_status = MagicMock()
    zb_resp.json.return_value = {"status": "valid"}
    mc_fb = MagicMock()
    mc_fb.get.side_effect = [RuntimeError("429"), zb_resp]
    with patch("app.marketing.enrichment.pattern_verify.has_mx_record", return_value=True):
        fb_res = infer_and_verify_email(
            decision_maker="Sarah Jenkins",
            domain="acme.example",
            provider="auto",
            api_keys={"millionverifier": "mv-k", "zerobounce": "zb-k"},
            client=mc_fb,
        )
    assert fb_res.found is True
    assert fb_res.provider == "zerobounce"

    # Graph validation catches invalid provider and out-of-range maxCandidates
    bad_pv = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "p",
                "type": "pattern_verify",
                "position": {"x": 0, "y": 100},
                "data": {"provider": "invalid_v", "maxCandidates": 99},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "p"}],
    }
    pv_val = validate_graph(bad_pv, {}, has_lead_set=True)
    assert pv_val["valid"] is False
    assert len(pv_val["errors"]) >= 2


def test_waterfall_enrich_runner_guards_webmail_and_saves_decision_makers(
    db_session: Session, user: User
) -> None:
    from app.marketing.enrichment.runner import execute_enrichment_node
    from app.scraping.common.waterfall.base import WaterfallResult

    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Waterfall Test")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(
        db_session,
        user,
        ls,
        website=None,
        email="joesplumbing@gmail.com",
        decision_maker=None,
    )
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Waterfall Test",
        lead_set_id=ls.id,
        status="draft",
        graph_json={"nodes": [], "edges": []},
    )
    db_session.add(auto)
    db_session.commit()

    # 1) Never query paid waterfall APIs on gmail.com
    with patch("app.marketing.enrichment.runner.run_waterfall_cascade") as wf_mock:
        outcome, summary, _ = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="waterfall_enrich",
            data={"onlyIfMissingOrGeneric": False},
        )
    assert outcome == "skipped"
    assert "corporate domain" in summary.lower()
    wf_mock.assert_not_called()

    # 2) Saves discovered email, mobile, AND decision maker (previously dropped!)
    lead.website = "https://acmedental.example"
    lead.email = "info@acmedental.example"
    lead.mobile_phone = None
    fake_wf = WaterfallResult(
        emails=["sarah@acmedental.example", "INFO@acmedental.example"],
        mobile_phones=["+15125550177"],
        decision_makers=[{"name": "Sarah Jenkins", "title": "Owner"}],
        provider_used="hunter",
    )
    with (
        patch(
            "app.marketing.enrichment.runner.get_all_waterfall_provider_keys",
            return_value={"hunter": "hk"},
        ),
        patch("app.marketing.enrichment.runner.run_waterfall_cascade", return_value=fake_wf),
    ):
        outcome, summary, _ = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="waterfall_enrich",
            data={"onlyIfMissingOrGeneric": True, "providers": ["hunter"]},
        )
    assert outcome == "enriched"
    assert lead.decision_maker == "Sarah Jenkins, Owner"
    assert lead.mobile_phone == "+15125550177"
    assert lead.email.startswith("sarah@acmedental.example")
    # Case-insensitive dedupe avoids counting INFO@acmedental.example as new
    assert "1 email(s)" in summary

    # 3) Graph validation catches unknown provider & warns on empty list
    bad_wf = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "w",
                "type": "waterfall_enrich",
                "position": {"x": 0, "y": 100},
                "data": {"providers": ["fake_api"]},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "w"}],
    }
    assert validate_graph(bad_wf, {}, has_lead_set=True)["valid"] is False

    empty_wf = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "w",
                "type": "waterfall_enrich",
                "position": {"x": 0, "y": 100},
                "data": {"providers": []},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "w"}],
    }
    val_empty = validate_graph(empty_wf, {}, has_lead_set=True)
    assert any("No waterfall providers" in (w["message"] or "") for w in val_empty["warnings"])


def test_verify_email_mx_hardening_null_mx_cache_disposable_and_promotion(
    db_session: Session, user: User
) -> None:
    import dns.exception

    from app.marketing.enrichment.runner import execute_enrichment_node
    from app.scraping.common.email_verify import (
        check_email_mx_detailed,
        clear_mx_cache,
        is_disposable_email_domain,
    )

    clear_mx_cache()

    # 1) RFC 7505 Null MX ("0 .") is rejected
    null_mx_rec = MagicMock(exchange=".")
    with patch("dns.resolver.resolve", return_value=[null_mx_rec]) as res_mock:
        assert check_email_mx_detailed("rejects-mail.example") == (False, "null_mx")
        # Second call hits TTL cache (no extra DNS lookup)
        assert check_email_mx_detailed("rejects-mail.example") == (False, "null_mx")
        assert res_mock.call_count == 1

    # 2) Valid MX is cached; transient DNS timeout is NOT cached
    good_rec = MagicMock(exchange="mail.good.example.")
    with patch("dns.resolver.resolve", return_value=[good_rec]) as res_mock:
        assert check_email_mx_detailed("good.example") == (True, "ok")
        assert check_email_mx_detailed("good.example") == (True, "ok")
        assert res_mock.call_count == 1

    with patch("dns.resolver.resolve", side_effect=dns.exception.Timeout()) as res_mock:
        assert check_email_mx_detailed("slow.example") == (False, "timeout")
        assert check_email_mx_detailed("slow.example") == (False, "timeout")
        assert res_mock.call_count == 2

    # 3) Disposable domain detection
    assert is_disposable_email_domain("mailinator.com") is True
    assert is_disposable_email_domain("sub.yopmail.com") is True
    assert is_disposable_email_domain("acme.example") is False

    # 4) Runner: scans CSV, skips disposable & dead domain, promotes valid email to primary
    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="MX Test")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(
        db_session,
        user,
        ls,
        email="temp@mailinator.com, owner@good.example",
    )
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="MX Test",
        lead_set_id=ls.id,
        status="draft",
        graph_json={"nodes": [], "edges": []},
    )
    db_session.add(auto)
    db_session.commit()

    def _fake_mx(dom: str) -> tuple[bool, str]:
        if dom == "good.example":
            return (True, "ok")
        if dom == "slow.example":
            return (False, "timeout")
        return (False, "no_mx")

    with patch("app.marketing.enrichment.runner.check_email_mx_detailed", side_effect=_fake_mx):
        # primary_only rejects mailinator.com
        o1, s1, b1 = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="verify_email_mx",
            data={"mxCheckMode": "primary_only"},
        )
        assert (o1, b1) == ("branched_invalid", "invalid")
        assert "disposable" in s1.lower()

        # any_valid promotes owner@good.example to primary
        o2, s2, b2 = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="verify_email_mx",
            data={"mxCheckMode": "any_valid", "promoteValidEmail": True},
        )
        assert (o2, b2) == ("branched_valid", "valid")
        assert "promoted" in s2.lower()
        assert lead.email == "owner@good.example, temp@mailinator.com"

        # Fail-open on DNS timeout vs strict reject
        lead.email = "owner@slow.example"
        o3, _s3, b3 = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="verify_email_mx",
            data={"failOpenOnTimeout": True},
        )
        assert (o3, b3) == ("branched_valid", "valid")

        o4, _s4, b4 = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="verify_email_mx",
            data={"failOpenOnTimeout": False},
        )
        assert (o4, b4) == ("branched_invalid", "invalid")

    # 5) Graph validation warns when verify_email_mx has no outgoing branches
    warn_mx = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {"id": "m", "type": "verify_email_mx", "position": {"x": 0, "y": 100}, "data": {}},
        ],
        "edges": [{"id": "e1", "source": "s", "target": "m"}],
    }
    val_mx = validate_graph(warn_mx, {}, has_lead_set=True)
    assert any("Verify Email MX" in (w["message"] or "") for w in val_mx["warnings"])


def test_site_audit_detects_missing_ssl_viewport_and_pixels() -> None:
    import httpx

    fake_public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    with patch("app.marketing.webhook.socket.getaddrinfo", return_value=fake_public_dns):

        def _old_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text="<html><body>Hello</body></html>",
                headers={"content-type": "text/html"},
                request=httpx.Request("GET", "http://old-site.example/"),
            )

        with httpx.Client(transport=httpx.MockTransport(_old_handler)) as old_client:
            res = audit_website("http://old-site.example/", client=old_client)
        assert res.ok is True
        assert res.has_ssl is False
        assert "no-ssl" in res.tags
        assert "not-mobile-friendly" in res.tags
        assert "no-analytics" in res.tags

        # 403 WAF block does NOT add false issue tags (no-analytics / not-mobile-friendly)
        def _waf_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                403, text="Just a moment...", headers={"content-type": "text/html"}
            )

        with httpx.Client(transport=httpx.MockTransport(_waf_handler)) as waf_client:
            waf_res = audit_website("https://waf.example/", client=waf_client)
        assert waf_res.ok is False
        assert waf_res.tags == []
        assert waf_res.issues == []

        # 404 flags broken-site without false missing-pixel tags
        def _nf_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                404, text="Not found", headers={"content-type": "text/html"}
            )

        with httpx.Client(transport=httpx.MockTransport(_nf_handler)) as nf_client:
            nf_res = audit_website("https://dead.example/", client=nf_client)
        assert nf_res.ok is False
        assert nf_res.tags == ["broken-site"]

        # Non-HTML content type skipped cleanly
        def _pdf_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, text="%PDF", headers={"content-type": "application/pdf"}
            )

        with httpx.Client(transport=httpx.MockTransport(_pdf_handler)) as pdf_client:
            pdf_res = audit_website("https://acme.example/menu.pdf", client=pdf_client)
        assert pdf_res.ok is False
        assert pdf_res.tags == []

        # Recognizes modern SMB booking/form & analytics tools
        def _good_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=(
                    '<meta name="viewport" content="width=device-width">'
                    '<script src="https://www.clarity.ms/tag/abc"></script>'
                    '<script src="https://connect.facebook.net/en_US/fbevents.js"></script>'
                    '<a href="https://app.getjobber.com/book">Book</a>'
                ),
                headers={"content-type": "text/html"},
            )

        with httpx.Client(transport=httpx.MockTransport(_good_handler)) as good_client:
            good_res = audit_website("https://modern.example/", client=good_client)
        assert good_res.ok is True
        assert good_res.has_ssl is True
        assert good_res.has_viewport is True
        assert good_res.has_analytics is True
        assert good_res.has_meta_pixel is True
        assert good_res.has_form_or_booking is True
        assert good_res.issues == []

    # Directory & SSRF URLs skipped without hitting HTTP client
    mc_skip = MagicMock()
    assert audit_website("https://www.facebook.com/acme", client=mc_skip).ok is False
    assert audit_website("http://127.0.0.1:8000", client=mc_skip).ok is False
    mc_skip.get.assert_not_called()

    # Graph validation rejects out-of-range slowThresholdMs
    bad_audit = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "a",
                "type": "site_audit",
                "position": {"x": 0, "y": 100},
                "data": {"slowThresholdMs": 100},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "a"}],
    }
    assert validate_graph(bad_audit, {}, has_lead_set=True)["valid"] is False


async def test_ai_icebreaker_hardening_cleanup_context_and_errors() -> None:
    from unittest.mock import AsyncMock

    from app.ai.icebreaker import (
        DEFAULT_ICEBREAKER_MODEL,
        IcebreakerGenerator,
        clean_icebreaker_text,
    )

    # Output cleanup strips quotes, subject lines, and leading greetings
    assert (
        clean_icebreaker_text('"Subject: Quick note\nHi Sarah, Love your 4.9 rating in Austin!"')
        == "Love your 4.9 rating in Austin!"
    )
    assert clean_icebreaker_text("   ") is None

    # Refuses to call API when lead has zero context
    gen_empty = IcebreakerGenerator(api_key="sk-test")
    gen_empty.client = MagicMock()
    gen_empty.client.messages.create = AsyncMock()
    assert await gen_empty.generate_icebreaker(None, None, None, None, None) is None
    assert "context" in (gen_empty.last_error or "").lower()
    gen_empty.client.messages.create.assert_not_called()

    # Uses modern default model, includes rich context, cleans output
    gen = IcebreakerGenerator(api_key="sk-test")
    assert gen.model == DEFAULT_ICEBREAKER_MODEL
    mock_msg = MagicMock()
    mock_msg.content = [MagicMock(text='"Hey Joe, Congrats on 180 five-star reviews in Austin!"')]
    gen.client = MagicMock()
    gen.client.messages.create = AsyncMock(return_value=mock_msg)
    out = await gen.generate_icebreaker(
        "Acme Plumbing",
        "Plumber",
        ["slow response"],
        None,
        "Mixed",
        city="Austin",
        state="TX",
        rating=4.9,
        reviews_count=180,
        tech_stack="WordPress",
        is_unclaimed=True,
        tags=["no-booking-form"],
        tone="direct",
        custom_instructions="Keep it punchy.",
    )
    assert out == "Congrats on 180 five-star reviews in Austin!"
    sent_prompt = gen.client.messages.create.call_args.kwargs["messages"][0]["content"]
    assert "4.9" in sent_prompt and "180" in sent_prompt
    assert "WordPress" in sent_prompt and "no-booking-form" in sent_prompt
    assert "Keep it punchy." in sent_prompt

    # Captures real API error message instead of silently swallowing it
    gen.client.messages.create = AsyncMock(side_effect=RuntimeError("rate limit exceeded"))
    assert await gen.generate_icebreaker("Acme", "Plumber", None, None, None) is None
    assert "rate limit exceeded" in (gen.last_error or "")

    # Graph validation rejects invalid model/tone
    bad_ice = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "i",
                "type": "ai_icebreaker",
                "position": {"x": 0, "y": 100},
                "data": {"model": "unknown-model", "tone": "angry"},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "i"}],
    }
    val = validate_graph(bad_ice, {}, has_lead_set=True)
    assert val["valid"] is False
    assert len(val["errors"]) >= 2


def test_ai_qualifier_hardening_json_bool_tags_and_branches(
    db_session: Session, user: User
) -> None:
    from app.marketing.enrichment.ai_qualifier import (
        parse_qualifier_response,
        qualify_lead_with_ai,
    )
    from app.marketing.enrichment.runner import execute_enrichment_node

    # Prose-wrapped JSON with string "false" must coerce to False (not bool("false") == True!)
    parsed = parse_qualifier_response(
        'Here is my verdict:\n```json\n'
        '{"qualified": "false", "reason": "National chain", '
        '"tags": ["Chain Brand!", "chain-brand", "  Skip  "]}\n```'
    )
    assert parsed["qualified"] is False
    assert parsed["reason"] == "National chain"
    assert parsed["tags"] == ["chain-brand", "skip"]

    # Context includes country, tags, has_email, has_phone
    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Qual Test")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(db_session, user, ls, tags="no-ssl, local", country="US")
    fake_resp = MagicMock()
    fake_resp.content = [
        MagicMock(text='{"qualified": true, "reason": "Strong fit", "tags": ["Hot Lead"]}')
    ]
    with patch("app.marketing.enrichment.ai_qualifier.Anthropic") as mock_anth:
        mock_anth.return_value.messages.create.return_value = fake_resp
        qres = qualify_lead_with_ai(
            lead, api_key="sk-test", criteria_prompt="US businesses with no-ssl tag"
        )
        sent = mock_anth.return_value.messages.create.call_args.kwargs["messages"][0]["content"]
    assert qres["ok"] is True
    assert qres["qualified"] is True
    assert qres["tags"] == ["hot-lead"]
    assert '"country": "US"' in sent
    assert "no-ssl" in sent

    # Runner: fail-closed vs fail-open on API error
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Qual Runner",
        lead_set_id=ls.id,
        status="draft",
        graph_json={"nodes": [], "edges": []},
    )
    db_session.add(auto)
    db_session.commit()
    err_res = {"ok": False, "qualified": False, "reason": "rate limit", "tags": []}
    with (
        patch("app.marketing.enrichment.runner.get_anthropic_api_key", return_value="sk-t"),
        patch("app.marketing.enrichment.runner.qualify_lead_with_ai", return_value=err_res),
    ):
        o1, s1, b1 = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="ai_qualifier",
            data={"criteria": "fit", "failOpenOnError": False},
        )
        assert (o1, b1) == ("branched_disqualified", "disqualified")
        assert "AI ERROR" in s1

        o2, _s2, b2 = execute_enrichment_node(
            db_session,
            automation=auto,
            result=lead,
            node_type="ai_qualifier",
            data={"criteria": "fit", "failOpenOnError": True},
        )
        assert (o2, b2) == ("branched_qualified", "qualified")

    # Graph validation warns when no Fit/No-Fit branches exist and rejects bad model
    bad_q = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "q",
                "type": "ai_qualifier",
                "position": {"x": 0, "y": 100},
                "data": {"criteria": "local", "model": "bad-model"},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "q"}],
    }
    qval = validate_graph(bad_q, {}, has_lead_set=True)
    assert qval["valid"] is False
    assert any("AI Qualifier" in (w["message"] or "") for w in qval["warnings"])


def test_move_to_lead_set_hardening_self_dedupe_and_remove(
    db_session: Session, user: User
) -> None:
    from app.marketing.enrichment.runner import execute_enrichment_node

    src = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Source Set")
    dst = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Target Set")
    db_session.add_all([src, dst])
    db_session.commit()
    lead = _make_lead(db_session, user, src)
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Move Test",
        lead_set_id=src.id,
        status="draft",
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "m",
                    "type": "move_to_lead_set",
                    "position": {"x": 0, "y": 100},
                    "data": {"targetLeadSetId": str(dst.id), "removeFromSource": False},
                },
            ],
            "edges": [{"id": "e1", "source": "s", "target": "m"}],
        },
    )
    db_session.add(auto)
    db_session.commit()

    # 1) Simulator previews target Lead Set name
    sim = simulate_workflow(db_session, auto, lead)
    m_step = next(t for t in sim["trace"] if t["nodeId"] == "m")
    assert "Target Set" in m_step["summary"]

    # 2) Self-copy/move skipped cleanly
    o_self, _s_self, _ = execute_enrichment_node(
        db_session,
        automation=auto,
        result=lead,
        node_type="move_to_lead_set",
        data={"targetLeadSetId": str(src.id)},
    )
    assert o_self == "skipped"

    # 3) First copy -> enriched; second copy (even after name change) -> skipped
    o1, _s1, _ = execute_enrichment_node(
        db_session,
        automation=auto,
        result=lead,
        node_type="move_to_lead_set",
        data={"targetLeadSetId": str(dst.id)},
    )
    assert o1 == "enriched"
    lead.name = "Acme Dental Renamed"
    o2, s2, _ = execute_enrichment_node(
        db_session,
        automation=auto,
        result=lead,
        node_type="move_to_lead_set",
        data={"targetLeadSetId": str(dst.id)},
    )
    assert o2 == "skipped"
    assert "Already in Lead Set" in s2

    # 4) removeFromSource removes lead from source even when already in target
    o3, s3, _ = execute_enrichment_node(
        db_session,
        automation=auto,
        result=lead,
        node_type="move_to_lead_set",
        data={"targetLeadSetId": str(dst.id), "removeFromSource": True},
    )
    assert o3 == "enriched"
    assert "Removed from source" in s3
    src_rows = db_session.execute(
        select(LeadSetMember).where(LeadSetMember.lead_set_id == src.id)
    ).scalars().all()
    assert len(src_rows) == 0

    # 5) Graph validation rejects invalid UUID targetLeadSetId
    bad_mv = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "m",
                "type": "move_to_lead_set",
                "position": {"x": 0, "y": 100},
                "data": {"targetLeadSetId": "not-a-uuid"},
            },
        ],
        "edges": [{"id": "e1", "source": "s", "target": "m"}],
    }
    assert validate_graph(bad_mv, {}, has_lead_set=True)["valid"] is False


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
