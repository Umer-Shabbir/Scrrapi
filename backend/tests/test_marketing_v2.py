"""Tests for Marketing v2 upgrades: spintax, unsubscribe, MX check, warmup,
bounce circuit breaker, sender pool rotation, A/B split, webhook node,
dry-run simulator, Unified Inbox, Analytics, Alerts, and global kill switch."""

from __future__ import annotations

import uuid
from datetime import timedelta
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
from app.db.models.marketing import (
    Automation,
    AutomationEnrollment,
    AutomationMessage,
    EmailAccount,
)
from app.db.models.result import Result
from app.db.models.suppression import SuppressionEntry
from app.db.models.user import User
from app.main import app
from app.marketing.circuit_breaker import check_bounce_circuit_breakers, effective_daily_limit
from app.marketing.crypto import encrypt_json
from app.marketing.engine import run_automation_batch
from app.marketing.graph import validate_graph
from app.marketing.mailers import SendResult
from app.marketing.simulator import simulate_workflow
from app.marketing.time_utils import utc_now
from app.marketing.tokens import apply_spintax, render_template
from app.marketing.unsubscribe import (
    apply_unsubscribe,
    create_unsubscribe_token,
    decode_unsubscribe_token,
)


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
    u = User(id=uuid.uuid4(), email="owner@local.test", password_hash="x", role="owner")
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


def _make_account(db: Session, user: User, email: str, provider: str = "smtp_imap", **kw):
    acc = EmailAccount(
        id=uuid.uuid4(),
        owner_id=user.id,
        label=email,
        provider=provider,
        email_address=email,
        credentials_encrypted=encrypt_json({"smtp_host": "smtp.test", "smtp_password": "pw"}),
        min_send_interval_s=0,
        daily_send_limit=kw.pop("daily_send_limit", 100),
        **kw,
    )
    db.add(acc)
    db.commit()
    return acc


def _make_lead(
    db: Session, user: User, lead_set: LeadSet, name: str, email: str | None
) -> Result:
    job = db.execute(select(Job).where(Job.created_by == user.id)).scalars().first()
    if job is None:
        job = Job(id=uuid.uuid4(), source="google", status="done", created_by=user.id)
        db.add(job)
        db.flush()
    res = Result(
        id=uuid.uuid4(),
        job_id=job.id,
        name=name,
        email=email,
        decision_maker="Alex Smith",
        city="Austin",
        rating=4.7,
        scraped_at=utc_now(),
    )
    db.add(res)
    db.flush()
    db.add(
        LeadSetMember(
            id=uuid.uuid4(),
            lead_set_id=lead_set.id,
            result_id=res.id,
            dedupe_key=compute_dedupe_key(res),
        )
    )
    db.commit()
    return res


def test_spintax_and_tokens_coexist() -> None:
    out = render_template(
        "{Hi|Hello|Hey} {{decision_maker_first_name|there}} at {{name}}",
        {"decision_maker_first_name": "Sam", "name": "Acme"},
        spintax_seed=42,
    )
    assert out.endswith("Sam at Acme")
    assert out.split()[0] in {"Hi", "Hello", "Hey"}
    assert "{" not in apply_spintax("{one|two}", seed=1)


def test_unsubscribe_token_and_auto_suppression(db_session: Session, user: User) -> None:
    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Set 1")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(db_session, user, ls, "Opt Out Co", "bye@optout.example")
    auto = Automation(id=uuid.uuid4(), owner_id=user.id, name="A1", lead_set_id=ls.id)
    db_session.add(auto)
    db_session.flush()
    enr = AutomationEnrollment(
        id=uuid.uuid4(),
        automation_id=auto.id,
        result_id=lead.id,
        dedupe_key="k1",
        recipient_email="bye@optout.example",
        status="waiting",
    )
    db_session.add(enr)
    db_session.commit()

    tok = create_unsubscribe_token(
        email="bye@optout.example",
        owner_id=str(user.id),
        enrollment_id=str(enr.id),
        result_id=str(lead.id),
    )
    data = decode_unsubscribe_token(tok)
    assert apply_unsubscribe(db_session, data) == "bye@optout.example"

    entry = db_session.execute(
        select(SuppressionEntry).where(SuppressionEntry.value == "bye@optout.example")
    ).scalar_one()
    assert entry.kind == "email"
    db_session.refresh(enr)
    db_session.refresh(lead)
    assert enr.status == "suppressed"
    assert lead.suppressed is True


def test_warmup_ramp_up_and_bounce_circuit_breaker(db_session: Session, user: User) -> None:
    now = utc_now()
    acc = _make_account(
        db_session,
        user,
        "warmup@agency.example",
        daily_send_limit=50,
        warmup_enabled=True,
        warmup_start_limit=10,
        warmup_daily_increment=5,
        warmup_started_at=now - timedelta(days=3),
        bounce_pause_threshold_pct=10,
    )
    # day 3 -> 10 + 3*5 = 25 (capped by 50)
    assert effective_daily_limit(acc, now) == 25

    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Breaker Test",
        status="active",
        bounce_pause_threshold_pct=10,
    )
    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Set")
    db_session.add_all([auto, ls])
    db_session.commit()
    lead = _make_lead(db_session, user, ls, "L1", "l1@example.com")
    enr = AutomationEnrollment(
        id=uuid.uuid4(),
        automation_id=auto.id,
        result_id=lead.id,
        dedupe_key="k",
        status="active",
    )
    db_session.add(enr)
    db_session.flush()

    # 10 sends, 2 bounced -> 20% >= 10% threshold
    for i in range(10):
        db_session.add(
            AutomationMessage(
                automation_id=auto.id,
                enrollment_id=enr.id,
                node_id="e1",
                email_account_id=acc.id,
                direction="outbound",
                recipient_email=f"t{i}@example.com",
                subject="Hi",
                body_text="Body",
                status="bounced" if i < 2 else "sent",
            )
        )
    db_session.commit()

    tripped = check_bounce_circuit_breakers(db_session, account=acc, automation=auto, now_utc=now)
    assert len(tripped) == 2
    assert acc.status == "disabled"
    assert auto.status == "paused"
    assert acc.paused_reason and "20.0%" in acc.paused_reason


def test_graph_validates_ab_split_and_webhook_and_pool() -> None:
    graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "ab",
                "type": "ab_split",
                "position": {"x": 0, "y": 100},
                "data": {"variantAPercent": 50},
            },
            {
                "id": "e1",
                "type": "send_smtp",
                "position": {"x": -100, "y": 200},
                "data": {"accountIds": ["a1", "a2"], "subject": "A", "bodyText": "Hi"},
            },
            {
                "id": "w1",
                "type": "webhook",
                "position": {"x": 100, "y": 200},
                "data": {"url": "https://hooks.example.com/x", "method": "POST"},
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 300}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s", "target": "ab"},
            {"id": "2", "source": "ab", "target": "e1", "sourceHandle": "a"},
            {"id": "3", "source": "ab", "target": "w1", "sourceHandle": "b"},
            {"id": "4", "source": "e1", "target": "end"},
            {"id": "5", "source": "w1", "target": "end"},
        ],
    }
    res = validate_graph(graph, {"a1": "smtp_imap", "a2": "smtp_imap"}, has_lead_set=True)
    assert res["valid"] is True


def test_sender_pool_rotation_ab_split_mx_and_webhook(
    db_session: Session, user: User
) -> None:
    a1 = _make_account(db_session, user, "s1@agency.example")
    a2 = _make_account(db_session, user, "s2@agency.example")
    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Pool Set")
    db_session.add(ls)
    db_session.commit()
    _make_lead(db_session, user, ls, "L1", "one@good.example")
    _make_lead(db_session, user, ls, "L2", "two@good.example")
    bad_lead = _make_lead(db_session, user, ls, "Bad MX", "nope@dead-mx.example")

    graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "e1",
                "type": "send_smtp",
                "position": {"x": 0, "y": 100},
                "data": {
                    "accountIds": [str(a1.id), str(a2.id)],
                    "subject": "{Hi|Hello} {{name}}",
                    "bodyText": "Note: {{unsubscribe_url}}",
                },
            },
            {
                "id": "w1",
                "type": "webhook",
                "position": {"x": 0, "y": 200},
                "data": {"url": "https://hooks.example.com/notify", "method": "POST"},
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 300}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s", "target": "e1"},
            {"id": "2", "source": "e1", "target": "w1"},
            {"id": "3", "source": "w1", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Pool Test",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
        verify_mx_before_send=True,
        include_unsubscribe_footer=True,
    )
    db_session.add(auto)
    db_session.commit()

    def _fake_mx(domain: str) -> bool:
        return domain == "good.example"

    mock_resp = MagicMock(status_code=200)
    with (
        patch("app.marketing.engine.has_mx_record", side_effect=_fake_mx),
        patch(
            "app.marketing.engine.send_for_account",
            return_value=SendResult(rfc_message_id="<x@agency>", provider_message_id="p1"),
        ),
        patch("app.marketing.engine.httpx.Client.request", return_value=mock_resp),
    ):
        run_automation_batch(db_session, auto, now_utc=utc_now())

    # Round-robin used both accounts across L1 & L2
    sent_msgs = db_session.execute(
        select(AutomationMessage).where(AutomationMessage.automation_id == auto.id)
    ).scalars().all()
    assert len(sent_msgs) == 2
    assert {m.sender_email for m in sent_msgs} == {"s1@agency.example", "s2@agency.example"}
    assert "unsubscribe/" in sent_msgs[0].body_text

    # Dead MX skipped as bounced
    bad_enr = db_session.execute(
        select(AutomationEnrollment).where(AutomationEnrollment.result_id == bad_lead.id)
    ).scalar_one()
    assert bad_enr.status == "bounced"

    # Dry-run simulator produces full trace without mutating DB
    good_lead = db_session.execute(
        select(Result).where(Result.email == "one@good.example")
    ).scalar_one()
    sim = simulate_workflow(db_session, auto, good_lead)
    assert sim["ok"] is True
    assert any(step["action"] == "would_send" for step in sim["trace"])
    assert any(step["action"] == "would_webhook" for step in sim["trace"])


def test_v2_api_inbox_analytics_settings_simulate_killswitch(
    client: TestClient, db_session: Session, user: User
) -> None:
    acc = _make_account(db_session, user, "inbox@agency.example")
    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Inbox Set")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(db_session, user, ls, "Hot Lead", "hot@lead.example")
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Seq",
        lead_set_id=ls.id,
        status="active",
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 100}, "data": {}},
            ],
            "edges": [{"id": "1", "source": "s", "target": "end"}],
        },
    )
    db_session.add(auto)
    db_session.flush()
    enr = AutomationEnrollment(
        id=uuid.uuid4(),
        automation_id=auto.id,
        result_id=lead.id,
        dedupe_key="k-inbox",
        recipient_email="hot@lead.example",
        status="replied",
        variant="a",
        replied_at=utc_now(),
    )
    db_session.add(enr)
    db_session.flush()
    inbound = AutomationMessage(
        automation_id=auto.id,
        enrollment_id=enr.id,
        node_id="e1",
        email_account_id=acc.id,
        direction="inbound",
        recipient_email=acc.email_address,
        sender_email="hot@lead.example",
        subject="Re: Quick note",
        body_text="Interested!",
        status="replied",
    )
    db_session.add(inbound)
    db_session.commit()

    # Settings
    with patch(
        "app.marketing.webhook.socket.getaddrinfo",
        return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
    ):
        s_put = client.put(
            "/api/marketing/settings",
            json={"webhookUrl": "https://hooks.example.com/alerts", "alertOnReply": True},
        )
    assert s_put.status_code == 200
    assert s_put.json()["webhookUrl"] == "https://hooks.example.com/alerts"

    # Inbox list + mark read
    inb = client.get("/api/marketing/inbox")
    assert inb.status_code == 200
    assert inb.json()["unreadCount"] == 1
    assert client.post(f"/api/marketing/inbox/{inbound.id}/read").status_code == 200
    assert client.get("/api/marketing/inbox").json()["unreadCount"] == 0

    # Analytics
    an = client.get("/api/marketing/analytics")
    assert an.status_code == 200
    assert an.json()["abVariants"][0]["variant"] == "A"

    # Simulate
    sim = client.post(f"/api/marketing/automations/{auto.id}/simulate", json={})
    assert sim.status_code == 200
    assert sim.json()["ok"] is True

    # Global kill switch
    ks = client.post("/api/marketing/automations/pause-all")
    assert ks.status_code == 200
    assert ks.json()["pausedCount"] == 1
    db_session.refresh(auto)
    assert auto.status == "paused"

    # Public unsubscribe endpoint (POST RFC 8058)
    tok = create_unsubscribe_token(
        email="hot@lead.example", owner_id=str(user.id), result_id=str(lead.id)
    )
    unsub = client.post(f"/api/marketing/unsubscribe/{tok}")
    assert unsub.status_code == 200
    assert unsub.json()["unsubscribed"] == "hot@lead.example"


def test_automation_analytics_includes_general_workflow_metrics(
    client: TestClient, db_session: Session, user: User
) -> None:
    from app.db.models.marketing import AutomationStepLog

    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Enrich Set")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(db_session, user, ls, "Enrich Co", None)
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Lead Enrichment Pipeline",
        lead_set_id=ls.id,
        status="active",
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {"id": "c1", "type": "clean_data", "position": {"x": 0, "y": 80}, "data": {}},
                {"id": "ai1", "type": "ai_qualifier", "position": {"x": 0, "y": 160}, "data": {}},
                {"id": "wh1", "type": "webhook", "position": {"x": 0, "y": 240}, "data": {}},
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 320}, "data": {}},
            ],
            "edges": [
                {"id": "1", "source": "s", "target": "c1"},
                {"id": "2", "source": "c1", "target": "ai1"},
                {"id": "3", "source": "ai1", "target": "wh1"},
                {"id": "4", "source": "wh1", "target": "end"},
            ],
        },
    )
    db_session.add(auto)
    db_session.flush()
    enr = AutomationEnrollment(
        id=uuid.uuid4(),
        automation_id=auto.id,
        result_id=lead.id,
        dedupe_key="k-enrich",
        status="completed",
    )
    db_session.add(enr)
    db_session.flush()
    now = utc_now()
    db_session.add_all(
        [
            AutomationStepLog(
                automation_id=auto.id,
                enrollment_id=enr.id,
                node_id="c1",
                node_type="clean_data",
                outcome="enriched",
                summary="Normalized fields",
                created_at=now,
            ),
            AutomationStepLog(
                automation_id=auto.id,
                enrollment_id=enr.id,
                node_id="ai1",
                node_type="ai_qualifier",
                outcome="branched_qualified",
                summary="AI QUALIFIED",
                created_at=now,
            ),
            AutomationStepLog(
                automation_id=auto.id,
                enrollment_id=enr.id,
                node_id="wh1",
                node_type="webhook",
                outcome="failed",
                summary="Timeout",
                created_at=now,
            ),
        ]
    )
    db_session.commit()

    listed = client.get("/api/marketing/automations")
    assert listed.status_code == 200
    body = listed.json()
    assert body["summary"]["totalStepsExecuted"] == 3
    assert body["summary"]["totalEnriched"] == 1
    assert body["summary"]["totalCompleted"] == 1
    item = body["items"][0]
    assert item["primaryType"] == "Multi-Step"
    assert item["hasEmailNodes"] is False
    assert set(item["typeTags"]) == {"Enrichment", "AI", "CRM & Webhooks"}

    an = client.get("/api/marketing/analytics")
    assert an.status_code == 200
    data = an.json()
    ov = data["overview"]
    assert ov["totalStepsExecuted"] == 3
    assert ov["stepsEnriched"] == 1
    assert ov["stepsBranched"] == 1
    assert ov["stepsFailed"] == 1
    assert ov["completionRatePct"] == 100.0
    assert ov["stepSuccessRatePct"] == 66.7
    assert len(data["dailyActivity"]) == 14
    assert data["dailyActivity"][-1]["total"] == 3
    assert {n["nodeType"] for n in data["nodePerformance"]} == {
        "clean_data",
        "ai_qualifier",
        "webhook",
    }
    assert {o["outcome"] for o in data["stepOutcomes"]} == {
        "enriched",
        "branched_qualified",
        "failed",
    }
    enrich_cat = next(c for c in data["categories"] if c["category"] == "enrichment")
    assert enrich_cat["flowsCount"] == 1
    assert enrich_cat["runs"] == 1


def test_inactive_queued_and_unique_enrolled_metrics(
    client: TestClient, db_session: Session, user: User
) -> None:
    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="Shared Set")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(db_session, user, ls, "Shared Co", "shared@example.com")

    stopped_auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Stopped Flow",
        lead_set_id=ls.id,
        status="stopped",
        graph_json={"nodes": [], "edges": []},
    )
    draft_auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="Draft Flow",
        lead_set_id=ls.id,
        status="draft",
        graph_json={"nodes": [], "edges": []},
    )
    db_session.add_all([stopped_auto, draft_auto])
    db_session.flush()
    db_session.add_all(
        [
            AutomationEnrollment(
                id=uuid.uuid4(),
                automation_id=stopped_auto.id,
                result_id=lead.id,
                dedupe_key="k-stopped",
                status="pending",
            ),
            AutomationEnrollment(
                id=uuid.uuid4(),
                automation_id=draft_auto.id,
                result_id=lead.id,
                dedupe_key="k-draft",
                status="waiting",
            ),
        ]
    )
    db_session.commit()

    listed = client.get("/api/marketing/automations").json()
    assert listed["summary"]["activeAutomations"] == 0
    assert listed["summary"]["totalRunning"] == 0
    assert listed["summary"]["totalInactiveQueued"] == 2
    assert listed["summary"]["totalEnrolled"] == 2
    assert listed["summary"]["uniqueEnrolled"] == 1

    an = client.get("/api/marketing/analytics").json()
    ov = an["overview"]
    assert ov["activeAutomations"] == 0
    assert ov["runningEnrollments"] == 0
    assert ov["inactiveQueuedEnrollments"] == 2
    assert ov["totalEnrolled"] == 2
    assert ov["uniqueEnrolled"] == 1
    assert all(a["running"] == 0 and a["queuedInactive"] == 1 for a in an["automations"])


def test_ab_split_hardening_sticky_and_safe_percent(db_session: Session, user: User) -> None:
    from app.marketing.engine import _execute_single_node_step, _pick_ab_variant

    ls = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="AB Set")
    db_session.add(ls)
    db_session.commit()
    lead = _make_lead(db_session, user, ls, "AB Co", "ab@example.com")
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=user.id,
        name="AB Test",
        lead_set_id=ls.id,
        status="active",
        ab_counter=0,
        graph_json={"nodes": [], "edges": []},
    )
    db_session.add(auto)
    db_session.flush()

    # Exact 50/50 over 100 leads, and safe handling of None / non-numeric percent
    picks = [_pick_ab_variant(auto, {"variantAPercent": None}) for _ in range(100)]
    assert picks.count("a") == 50
    assert picks.count("b") == 50
    assert _pick_ab_variant(auto, {"variantAPercent": "invalid"}) in {"a", "b"}

    # Sticky variant per node (retry does not re-roll or bump ab_counter)
    enr = AutomationEnrollment(
        id=uuid.uuid4(),
        automation_id=auto.id,
        result_id=lead.id,
        dedupe_key="ab-k",
        status="active",
        node_state_json={},
    )
    db_session.add(enr)
    db_session.flush()
    before_counter = auto.ab_counter
    node = {"id": "ab1", "type": "ab_split", "data": {"variantAPercent": 50}}
    outgoing = {"ab1": [{"source": "ab1", "target": "end", "sourceHandle": "a"},
                        {"source": "ab1", "target": "end", "sourceHandle": "b"}]}
    _k1, _t1, h1, _l1 = _execute_single_node_step(
        db_session,
        automation=auto,
        enrollment=enr,
        result=lead,
        node_id="ab1",
        node=node,
        outgoing_by_source=outgoing,
        score_weights={},
        now_utc=utc_now(),
    )
    mid_counter = auto.ab_counter
    assert mid_counter == before_counter + 1
    assert enr.node_state_json["last_node"]["type"] == "ab_split"
    assert enr.node_state_json["last_node"]["branch"] == h1

    # Re-running the same node for the same enrollment stays sticky
    _k2, _t2, h2, _l2 = _execute_single_node_step(
        db_session,
        automation=auto,
        enrollment=enr,
        result=lead,
        node_id="ab1",
        node=node,
        outgoing_by_source=outgoing,
        score_weights={},
        now_utc=utc_now(),
    )
    assert h2 == h1
    assert auto.ab_counter == mid_counter

