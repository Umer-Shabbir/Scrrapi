"""Unit + end-to-end API tests for Lead Sets (identity dedupe, CRUD, merge,
split, move, filtering, sorting, bulk actions, export, and safe job deletion)."""

from __future__ import annotations

import uuid
from datetime import datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_app_db, get_current_user
from app.core.lead_identity import compute_dedupe_key, pick_newer
from app.db.base import AppBase
from app.db.models.job import Job
from app.db.models.lead_set import LeadSet, LeadSetMember
from app.db.models.result import Result
from app.db.models.user import User
from app.main import app
from app.workers.control import delete_job


def _make_result(
    job_id: uuid.UUID,
    *,
    name: str = "Acme Plumbing",
    category: str = "Plumber",
    city: str = "Austin",
    state: str = "TX",
    phone: str | None = "(512) 555-0100",
    email: str | None = "info@acme.example",
    website: str | None = "https://www.acme.example",
    address: str | None = "100 Main St",
    place_key: str | None = None,
    rating: float | None = 4.6,
    reviews_count: int | None = 42,
    sentiment_label: str | None = "Positive",
    decision_maker: str | None = None,
    mobile_phone: str | None = None,
    is_unclaimed: bool | None = False,
    suppressed: bool = False,
    status: str = "open",
    tags: str | None = None,
    ai_icebreaker: str | None = None,
    latitude: float | None = 30.2672,
    longitude: float | None = -97.7431,
    scraped_at: datetime | None = None,
    facebook: str | None = None,
) -> Result:
    return Result(
        id=uuid.uuid4(),
        job_id=job_id,
        name=name,
        category=category,
        city=city,
        state=state,
        phone=phone,
        email=email,
        website=website,
        address=address,
        place_key=place_key,
        rating=rating,
        reviews_count=reviews_count,
        sentiment_label=sentiment_label,
        decision_maker=decision_maker,
        mobile_phone=mobile_phone,
        is_unclaimed=is_unclaimed,
        suppressed=suppressed,
        status=status,
        tags=tags,
        ai_icebreaker=ai_icebreaker,
        latitude=latitude,
        longitude=longitude,
        facebook=facebook,
        scraped_at=scraped_at or datetime(2026, 12, 1, 12, 0),
    )


# ------------------------------------------------------------ identity / dedupe


def test_compute_dedupe_key_prefers_place_key() -> None:
    jid = uuid.uuid4()
    r1 = _make_result(jid, place_key="abc123", phone="512-555-0100")
    r2 = _make_result(jid, place_key="abc123", phone="512-555-9999", name="Different Name")
    assert compute_dedupe_key(r1) == "pk:abc123"
    assert compute_dedupe_key(r1) == compute_dedupe_key(r2)


def test_compute_dedupe_key_normalizes_name_and_phone() -> None:
    jid = uuid.uuid4()
    r1 = _make_result(jid, name="Acme Plumbing, LLC!", phone="+1 (512) 555-0100")
    r2 = _make_result(jid, name="acme plumbing llc", phone="512.555.0100, 512-555-9999")
    assert compute_dedupe_key(r1) == compute_dedupe_key(r2)
    assert compute_dedupe_key(r1).startswith("np:")


def test_compute_dedupe_key_normalizes_name_and_domain() -> None:
    jid = uuid.uuid4()
    r1 = _make_result(jid, phone=None, website="https://www.acme.example/about?ref=1")
    r2 = _make_result(jid, phone=None, website="http://acme.example/contact")
    assert compute_dedupe_key(r1) == compute_dedupe_key(r2)
    assert compute_dedupe_key(r1).startswith("nw:")


def test_compute_dedupe_key_falls_back_to_address_then_id() -> None:
    jid = uuid.uuid4()
    r1 = _make_result(jid, phone=None, website=None, address="100 Main St.", city="Austin")
    r2 = _make_result(jid, phone=None, website=None, address="100 Main St", city="austin")
    assert compute_dedupe_key(r1) == compute_dedupe_key(r2)
    assert compute_dedupe_key(r1).startswith("na:")

    r3 = _make_result(jid, name="", phone=None, website=None, address=None, city="")
    r4 = _make_result(jid, name="", phone=None, website=None, address=None, city="")
    assert compute_dedupe_key(r3) == f"id:{r3.id}"
    assert compute_dedupe_key(r3) != compute_dedupe_key(r4)


def test_pick_newer_compares_scraped_at() -> None:
    jid = uuid.uuid4()
    older = _make_result(jid, scraped_at=datetime(2026, 10, 1))
    newer = _make_result(jid, scraped_at=datetime(2026, 11, 1))
    assert pick_newer(newer, older) is True
    assert pick_newer(older, newer) is False


# ------------------------------------------------------------ API fixture


@pytest.fixture()
def env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AppBase.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db: Session = TestingSession()

    user_a = User(id=uuid.uuid4(), email="a@example.com", password_hash="x", role="owner")
    user_b = User(id=uuid.uuid4(), email="b@example.com", password_hash="x", role="owner")
    db.add_all([user_a, user_b])

    job1 = Job(
        id=uuid.uuid4(),
        source="google",
        status="done",
        name="Austin Plumbers",
        created_by=user_a.id,
    )
    job2 = Job(
        id=uuid.uuid4(),
        source="bing",
        status="done",
        name="Austin Re-scrape",
        created_by=user_a.id,
    )
    job_b = Job(
        id=uuid.uuid4(),
        source="google",
        status="done",
        name="User B Job",
        created_by=user_b.id,
    )
    db.add_all([job1, job2, job_b])

    # Duplicate business across job1 (older) and job2 (newer) via place_key
    r_acme_old = _make_result(
        job1.id,
        name="Acme Plumbing",
        place_key="pk_acme",
        rating=4.2,
        email=None,
        decision_maker=None,
        scraped_at=datetime(2026, 11, 1, 9, 0),
    )
    r_acme_new = _make_result(
        job2.id,
        name="Acme Plumbing",
        place_key="pk_acme",
        rating=4.9,
        email="owner@acme.example",
        decision_maker="Jane Doe",
        mobile_phone="512-555-7777",
        ai_icebreaker="Loved your 5-star reviews in Austin!",
        tags="vip, hot",
        scraped_at=datetime(2026, 12, 1, 9, 0),
    )
    r_beta = _make_result(
        job1.id,
        name="Beta Electric",
        category="Electrician",
        city="Dallas",
        state="TX",
        phone="214-555-0199",
        email="hi@beta.example",
        rating=3.8,
        reviews_count=12,
        sentiment_label="Negative",
        is_unclaimed=True,
        facebook="https://facebook.com/betaelectric",
        status="claimed",
        tags="follow-up",
        scraped_at=datetime(2026, 11, 5, 9, 0),
    )
    r_gamma = _make_result(
        job2.id,
        name="Gamma HVAC",
        category="HVAC",
        city="Houston",
        state="TX",
        phone=None,
        email=None,
        website=None,
        rating=4.5,
        reviews_count=88,
        sentiment_label="Positive",
        suppressed=True,
        scraped_at=datetime(2026, 12, 2, 9, 0),
    )
    r_other_user = _make_result(job_b.id, name="Other User Biz")

    db.add_all([r_acme_old, r_acme_new, r_beta, r_gamma, r_other_user])
    db.commit()

    def _override_db():
        yield db

    current = {"user": user_a}

    def _override_user():
        return current["user"]

    app.dependency_overrides[get_app_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user

    try:
        with TestClient(app) as client:
            yield {
                "client": client,
                "db": db,
                "current": current,
                "user_a": user_a,
                "user_b": user_b,
                "job1": job1,
                "job2": job2,
                "r_acme_old": r_acme_old,
                "r_acme_new": r_acme_new,
                "r_beta": r_beta,
                "r_gamma": r_gamma,
                "r_other_user": r_other_user,
            }
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()


# ------------------------------------------------------------ API tests


def test_crud_strict_dedupe_keeps_newest_across_jobs(env) -> None:
    c: TestClient = env["client"]

    # Create set seeded with job1 (acme_old + beta)
    res = c.post(
        "/api/lead-sets/",
        json={
            "name": "TX Outreach",
            "description": "High-value targets",
            "color": "blue",
            "jobIds": [str(env["job1"].id)],
        },
    )
    assert res.status_code == 201
    set_data = res.json()
    set_id = set_data["id"]
    assert set_data["leadsCount"] == 2
    assert set_data["mergeStats"]["added"] == 2

    # Add job2 (acme_new + gamma): acme_new MUST replace acme_old!
    add_res = c.post(
        f"/api/lead-sets/{set_id}/members",
        json={"jobIds": [str(env["job2"].id)]},
    )
    assert add_res.status_code == 200
    stats = add_res.json()
    assert stats["added"] == 1  # gamma
    assert stats["replacedOlder"] == 1  # acme_new replaced acme_old
    assert stats["skippedDuplicates"] == 0
    assert stats["totalCount"] == 3

    # Verify acme_new is stored, NOT acme_old
    leads = c.get(f"/api/lead-sets/leads?set_id={set_id}").json()
    ids = {row["id"] for row in leads["items"]}
    assert str(env["r_acme_new"].id) in ids
    assert str(env["r_acme_old"].id) not in ids
    assert str(env["r_beta"].id) in ids
    assert str(env["r_gamma"].id) in ids

    # Adding job1 again should skip acme_old (older) and beta (same)
    readd = c.post(
        f"/api/lead-sets/{set_id}/members",
        json={"jobIds": [str(env["job1"].id)]},
    ).json()
    assert readd["added"] == 0
    assert readd["replacedOlder"] == 0
    assert readd["skippedDuplicates"] == 2
    assert readd["totalCount"] == 3

    # Detail stats
    detail = c.get(f"/api/lead-sets/{set_id}").json()
    assert detail["stats"]["total"] == 3
    assert detail["stats"]["withEmail"] == 2
    assert detail["stats"]["withDecisionMaker"] == 1
    assert detail["stats"]["unclaimed"] == 1
    assert len(detail["stats"]["jobBreakdown"]) == 2

    # Update & delete Set (underlying Result rows stay intact!)
    patch_res = c.patch(f"/api/lead-sets/{set_id}", json={"name": "TX VIP", "color": "green"})
    assert patch_res.status_code == 200
    assert patch_res.json()["name"] == "TX VIP"
    assert patch_res.json()["color"] == "green"

    del_res = c.delete(f"/api/lead-sets/{set_id}")
    assert del_res.status_code == 204
    assert env["db"].get(Result, env["r_acme_new"].id) is not None


def test_merge_split_and_move_sets(env) -> None:
    c: TestClient = env["client"]

    s1 = c.post(
        "/api/lead-sets/",
        json={"name": "Set 1", "resultIds": [str(env["r_acme_old"].id), str(env["r_beta"].id)]},
    ).json()
    s2 = c.post(
        "/api/lead-sets/",
        json={"name": "Set 2", "resultIds": [str(env["r_acme_new"].id), str(env["r_gamma"].id)]},
    ).json()

    # Merge s1 + s2 into a brand new set (keep sources)
    merged = c.post(
        "/api/lead-sets/merge",
        json={
            "sourceSetIds": [s1["id"], s2["id"]],
            "newName": "Merged Master",
            "color": "purple",
            "deleteSources": False,
        },
    )
    assert merged.status_code == 200
    mdata = merged.json()
    master_id = mdata["targetSet"]["id"]
    assert mdata["targetSet"]["leadsCount"] == 3  # acme deduped!
    assert mdata["mergeStats"]["skippedDuplicates"] == 1
    assert mdata["deletedSources"] == 0

    master_leads = c.get(f"/api/lead-sets/leads?set_id={master_id}").json()["items"]
    master_ids = {r["id"] for r in master_leads}
    assert str(env["r_acme_new"].id) in master_ids
    assert str(env["r_acme_old"].id) not in master_ids

    # Split beta out of Merged Master (removeFromSource=True)
    split_res = c.post(
        f"/api/lead-sets/{master_id}/split",
        json={
            "name": "Electricians Split",
            "color": "pink",
            "resultIds": [str(env["r_beta"].id)],
            "removeFromSource": True,
        },
    )
    assert split_res.status_code == 201
    split_id = split_res.json()["newSet"]["id"]
    assert split_res.json()["newSet"]["leadsCount"] == 1
    assert split_res.json()["sourceSet"]["leadsCount"] == 2
    assert split_res.json()["removedFromSource"] == 1

    # Move gamma from Merged Master to Electricians Split
    move_res = c.post(
        f"/api/lead-sets/{master_id}/move",
        json={"resultIds": [str(env["r_gamma"].id)], "targetSetId": split_id},
    )
    assert move_res.status_code == 200
    assert move_res.json()["sourceSet"]["leadsCount"] == 1
    assert move_res.json()["targetSet"]["leadsCount"] == 2

    # Remove via POST alias
    rem_res = c.post(
        f"/api/lead-sets/{split_id}/members/remove",
        json={"resultIds": [str(env["r_gamma"].id)]},
    )
    assert rem_res.status_code == 200
    assert rem_res.json()["removed"] == 1
    assert rem_res.json()["totalCount"] == 1

    # Merge s1 + s2 into existing split_id and delete sources
    merge2 = c.post(
        "/api/lead-sets/merge",
        json={
            "sourceSetIds": [s1["id"], s2["id"]],
            "targetSetId": split_id,
            "deleteSources": True,
        },
    )
    assert merge2.status_code == 200
    assert merge2.json()["deletedSources"] == 2
    assert merge2.json()["targetSet"]["leadsCount"] == 3


def test_filter_sort_facets_bulk_and_export(env) -> None:
    c: TestClient = env["client"]

    s = c.post(
        "/api/lead-sets/",
        json={"name": "All Mine", "resultIds": [str(env["r_acme_new"].id)]},
    ).json()

    # Summary counts (4 leads owned by user_a, 1 assigned)
    listed = c.get("/api/lead-sets/").json()
    assert listed["summary"]["allLeadsCount"] == 4
    assert listed["summary"]["unassignedCount"] == 3
    assert listed["summary"]["setsCount"] == 1

    # Unassigned scope
    unassigned = c.get("/api/lead-sets/leads?set_id=unassigned").json()
    assert unassigned["total"] == 3

    # Search, filters, facets
    assert c.get("/api/lead-sets/leads?q=Jane%20Doe").json()["total"] == 1
    assert c.get("/api/lead-sets/leads?has_decision_maker=true").json()["total"] == 1
    assert c.get("/api/lead-sets/leads?has_socials=true").json()["total"] == 1
    assert c.get("/api/lead-sets/leads?is_unclaimed=true").json()["total"] == 1
    assert c.get("/api/lead-sets/leads?suppressed=exclude").json()["total"] == 3
    assert c.get("/api/lead-sets/leads?suppressed=only").json()["total"] == 1
    assert c.get("/api/lead-sets/leads?min_rating=4.5").json()["total"] == 2
    assert c.get("/api/lead-sets/leads?sentiment=Negative").json()["total"] == 1
    assert c.get("/api/lead-sets/leads?status=claimed").json()["total"] == 1
    assert c.get("/api/lead-sets/leads?tag=vip").json()["total"] == 1
    assert c.get(f"/api/lead-sets/leads?job_ids={env['job2'].id}").json()["total"] == 2

    # Score sorting + aiIcebreaker + sets membership attached
    by_score = c.get("/api/lead-sets/leads?sort_by=score&sort_dir=desc").json()
    scores = [row["score"]["value"] for row in by_score["items"]]
    assert scores == sorted(scores, reverse=True)
    top = by_score["items"][0]
    assert top["id"] == str(env["r_acme_new"].id)
    assert top["aiIcebreaker"] == "Loved your 5-star reviews in Austin!"
    assert top["sets"] == [{"id": s["id"], "name": "All Mine", "color": "yellow"}]

    # Facets
    facets = c.get("/api/lead-sets/facets").json()
    assert len(facets["jobs"]) == 2
    assert "Plumber" in facets["categories"]
    assert "Austin" in facets["cities"]
    assert "vip" in facets["tags"]

    # Bulk update tags/status/suppressed
    bulk = c.post(
        "/api/lead-sets/leads/bulk",
        json={
            "resultIds": [str(env["r_beta"].id), str(env["r_gamma"].id)],
            "status": "claimed",
            "addTags": ["campaign-q1"],
            "suppressed": False,
        },
    )
    assert bulk.status_code == 200
    assert bulk.json()["updated"] == 2
    assert c.get("/api/lead-sets/leads?tag=campaign-q1").json()["total"] == 2
    assert c.get("/api/lead-sets/leads?suppressed=only").json()["total"] == 0

    # Exports (CSV / XLSX / KML)
    for fmt in ("csv", "xlsx", "kml"):
        url = (
            f"/api/lead-sets/export?set_id={s['id']}"
            f"&format={fmt}&columns=identity,contact,scoring"
        )
        exp = c.get(url)
        assert exp.status_code == 200
        assert len(exp.content) > 50
        assert f".{fmt}" in exp.headers.get("content-disposition", "")

    # Membership lookup endpoint for LeadDetailDrawer
    by_lead = c.get(f"/api/lead-sets/by-lead/{env['r_acme_new'].id}")
    assert by_lead.status_code == 200
    assert by_lead.json()["sets"] == [{"id": s["id"], "name": "All Mine", "color": "yellow"}]
    assert len(by_lead.json()["allSets"]) == 1


def test_ownership_isolation(env) -> None:
    c: TestClient = env["client"]
    s = c.post(
        "/api/lead-sets/",
        json={"name": "Private Set", "resultIds": [str(env["r_acme_new"].id)]},
    ).json()

    env["current"]["user"] = env["user_b"]
    assert c.get("/api/lead-sets/").json()["items"] == []
    assert c.get(f"/api/lead-sets/{s['id']}").status_code == 404
    assert c.patch(f"/api/lead-sets/{s['id']}", json={"name": "Hack"}).status_code == 404
    assert c.delete(f"/api/lead-sets/{s['id']}").status_code == 404


def test_delete_job_cleans_up_lead_set_members(env) -> None:
    db: Session = env["db"]
    c: TestClient = env["client"]
    s = c.post(
        "/api/lead-sets/",
        json={"name": "Keep Safe", "resultIds": [str(env["r_beta"].id), str(env["r_gamma"].id)]},
    ).json()

    with patch("app.workers.control.dispatch_ready_targets", return_value=0):
        outcome = delete_job(db, env["job1"])
    assert outcome["results"] == 2

    remaining = db.execute(
        select(LeadSetMember).where(LeadSetMember.lead_set_id == uuid.UUID(s["id"]))
    ).scalars().all()
    assert len(remaining) == 1
    assert remaining[0].result_id == env["r_gamma"].id
    assert db.get(LeadSet, uuid.UUID(s["id"])) is not None


def test_custom_filter_rules_and_select_all_ids(env) -> None:
    import json

    db: Session = env["db"]
    c: TestClient = env["client"]

    # Add whitespace-only address + no website row to verify trimmed emptiness
    r_blank = _make_result(
        env["job2"].id,
        name="Blank Addr Co",
        category="Roofer",
        city="Miami",
        state="FL",
        address="   ",
        website="",
        email=None,
        phone="305-555-0101",
        rating=None,
        reviews_count=0,
        scraped_at=datetime(2026, 12, 3, 15, 0),
    )
    db.add(r_blank)
    db.commit()

    # has_address quick flag (true/false) + trimmed check
    assert c.get("/api/lead-sets/leads?has_address=false").json()["total"] == 1
    assert c.get("/api/lead-sets/leads?has_address=false").json()["items"][0]["id"] == str(r_blank.id)
    assert c.get("/api/lead-sets/leads?has_address=true").json()["total"] == 4
    assert c.get("/api/lead-sets/leads?has_socials=false").json()["total"] == 4

    # Custom rule: website is missing (matches gamma + r_blank)
    f_no_web = json.dumps({"match": "all", "rules": [{"field": "website", "op": "is_empty"}]})
    res_no_web = c.get("/api/lead-sets/leads", params={"filters": f_no_web}).json()
    assert res_no_web["total"] == 2
    assert {r["id"] for r in res_no_web["items"]} == {str(env["r_gamma"].id), str(r_blank.id)}

    # Custom rule: website missing AND phone present (only r_blank)
    f_no_web_phone = json.dumps({
        "match": "all",
        "rules": [
            {"field": "website", "op": "is_empty"},
            {"field": "phone", "op": "is_not_empty"},
        ],
    })
    res = c.get("/api/lead-sets/leads", params={"filters": f_no_web_phone}).json()
    assert res["total"] == 1
    assert res["items"][0]["id"] == str(r_blank.id)

    # Custom rule: has a full set of columns (website + email + phone + decision_maker)
    f_full = json.dumps({
        "match": "all",
        "rules": [
            {"field": "website", "op": "is_not_empty"},
            {"field": "email", "op": "is_not_empty"},
            {"field": "phone", "op": "is_not_empty"},
            {"field": "decision_maker", "op": "is_not_empty"},
        ],
    })
    res_full = c.get("/api/lead-sets/leads", params={"filters": f_full}).json()
    assert res_full["total"] == 1
    assert res_full["items"][0]["id"] == str(env["r_acme_new"].id)

    # Match ANY (OR) combining SQL rule + computed score rule
    f_or_score = json.dumps({
        "match": "any",
        "rules": [
            {"field": "address", "op": "is_empty"},
            {"field": "score", "op": "gte", "value": "80"},
        ],
    })
    res_or = c.get("/api/lead-sets/leads", params={"filters": f_or_score}).json()
    or_ids = {r["id"] for r in res_or["items"]}
    assert str(r_blank.id) in or_ids
    assert str(env["r_acme_new"].id) in or_ids

    # Select All IDs endpoint matches exact same filter & supports truncation
    ids_res = c.get("/api/lead-sets/leads/ids", params={"filters": f_or_score}).json()
    assert ids_res["total"] == res_or["total"]
    assert set(ids_res["ids"]) == or_ids
    assert ids_res["truncated"] is False

    ids_trunc = c.get("/api/lead-sets/leads/ids", params={"limit": 2}).json()
    assert len(ids_trunc["ids"]) == 2
    assert ids_trunc["total"] == 5
    assert ids_trunc["truncated"] is True

    # Negated text operator preserves NULL rows (r_acme_old has email=None, r_gamma=None, r_blank=None)
    f_not_email = json.dumps({
        "match": "all",
        "rules": [{"field": "email", "op": "not_contains", "value": "acme"}],
    })
    res_not = c.get("/api/lead-sets/leads", params={"filters": f_not_email}).json()
    assert res_not["total"] == 4
    assert str(env["r_acme_new"].id) not in {r["id"] for r in res_not["items"]}

    # Virtual job_name + job_source + socials + date filters
    f_job = json.dumps({"match": "all", "rules": [{"field": "job_source", "op": "equals", "value": "bing"}]})
    assert c.get("/api/lead-sets/leads", params={"filters": f_job}).json()["total"] == 3

    f_socials = json.dumps({"match": "all", "rules": [{"field": "socials", "op": "contains", "value": "betaelectric"}]})
    assert c.get("/api/lead-sets/leads", params={"filters": f_socials}).json()["total"] == 1

    f_date_on = json.dumps({"match": "all", "rules": [{"field": "scraped_at", "op": "on", "value": "2026-12-03"}]})
    assert c.get("/api/lead-sets/leads", params={"filters": f_date_on}).json()["total"] == 1

    # Export works with custom filters JSON param
    exp = c.get("/api/lead-sets/export", params={"format": "csv", "filters": f_no_web_phone})
    assert exp.status_code == 200
    assert "Blank Addr Co" in exp.content.decode("utf-8")
    assert "Acme Plumbing" not in exp.content.decode("utf-8")

    # Validation errors return 422
    assert c.get("/api/lead-sets/leads", params={"filters": "{bad"}).status_code == 422
    assert c.get("/api/lead-sets/leads", params={"filters": json.dumps({"match": "all", "rules": [{"field": "drop_table", "op": "is_empty"}]})}).status_code == 422
    assert c.get("/api/lead-sets/leads", params={"filters": json.dumps({"match": "all", "rules": [{"field": "website", "op": "bogus"}]})}).status_code == 422
    assert c.get("/api/lead-sets/leads", params={"filters": json.dumps({"match": "xor", "rules": []})}).status_code == 422
