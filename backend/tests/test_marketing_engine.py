"""Integration + API tests for Marketing Automations engine, reply detection,
continuous Lead Set auto-enrollment, suppression, send windows, and REST endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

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
    AutomationStepLog,
    EmailAccount,
)
from app.db.models.result import Result
from app.db.models.suppression import SuppressionEntry
from app.db.models.user import User
from app.main import app
from app.marketing.crypto import encrypt_json
from app.marketing.engine import (
    advance_enrollment,
    is_within_send_window,
    run_automation_batch,
    sync_enrollments,
)
from app.marketing.mailers import SendResult
from app.marketing.reply_detector import apply_detected_event, is_bounce_message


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
def test_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email="marketer@local.test",
        password_hash="hashed",
        role="owner",
    )
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture()
def api_client(db_session: Session, test_user: User):
    def _override_db():
        yield db_session

    def _override_user():
        return test_user

    app.dependency_overrides[get_app_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _seed_lead(
    db: Session,
    user: User,
    lead_set: LeadSet,
    *,
    name: str,
    email: str | None,
    suppressed: bool = False,
    decision_maker: str | None = "Jane Doe",
    website: str | None = None,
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
        decision_maker=decision_maker,
        website=website,
        city="Austin",
        suppressed=suppressed,
        status="open",
        scraped_at=datetime(2026, 12, 1, 12, 0),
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


def test_send_window_respects_timezone_and_days() -> None:
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        name="Window test",
        timezone="America/Chicago",  # CST = UTC-6 in winter
        send_window_json={
            "enabled": True,
            "days": [0, 1, 2, 3, 4],
            "startHour": "09:00",
            "endHour": "17:00",
        },
    )
    # Monday 2026-12-28 16:00 UTC -> 10:00 AM CST (inside)
    assert is_within_send_window(auto, datetime(2026, 12, 28, 16, 0)) is True
    # Monday 2026-12-28 13:00 UTC -> 07:00 AM CST (before)
    assert is_within_send_window(auto, datetime(2026, 12, 28, 13, 0)) is False
    # Sunday 2026-12-27 16:00 UTC -> Sunday (outside)
    assert is_within_send_window(auto, datetime(2026, 12, 27, 16, 0)) is False


def test_bounce_detection_heuristics() -> None:
    assert is_bounce_message("mailer-daemon@googlemail.com", "Delivery Status Notification", {})
    assert is_bounce_message(
        "ops@domain.com", "Re: Quick question", {"x-failed-recipients": "a@b.com"}
    )
    assert not is_bounce_message("sarah@acme.com", "Re: Quick question", {})


def test_engine_continuous_enrollment_suppression_delay_condition_and_reply(
    db_session: Session, test_user: User
) -> None:
    lead_set = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="Austin Plumbers")
    db_session.add(lead_set)
    account = EmailAccount(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        label="Agency Gmail",
        provider="gmail_oauth",
        email_address="alex@agency.example",
        sender_name="Alex",
        status="connected",
        credentials_encrypted=encrypt_json({"access_token": "tok", "refresh_token": "ref"}),
        daily_send_limit=20,
        min_send_interval_s=0,
    )
    db_session.add(account)
    db_session.commit()

    # Global suppression entry for blocked.example
    db_session.add(
        SuppressionEntry(
            id=uuid.uuid4(),
            kind="domain",
            value="blocked.example",
            created_by=test_user.id,
        )
    )
    db_session.commit()

    lead1 = _seed_lead(
        db_session,
        test_user,
        lead_set,
        name="Alpha Plumbing",
        email="alpha@alpha.example",
    )
    _seed_lead(
        db_session,
        test_user,
        lead_set,
        name="Blocked Corp",
        email="info@blocked.example",
        website="https://www.blocked.example",
    )

    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "e1",
                "type": "send_gmail",
                "position": {"x": 0, "y": 100},
                "data": {
                    "accountId": str(account.id),
                    "subject": "Hi {{decision_maker_first_name|there}} at {{name}}",
                    "bodyText": "Quick note for {{city}}.",
                },
            },
            {
                "id": "d1",
                "type": "delay",
                "position": {"x": 0, "y": 200},
                "data": {"amount": 1, "unit": "hours"},
            },
            {
                "id": "c1",
                "type": "condition",
                "position": {"x": 0, "y": 300},
                "data": {"ruleType": "has_replied"},
            },
            {
                "id": "u1",
                "type": "update_lead",
                "position": {"x": -100, "y": 400},
                "data": {"addTags": ["replied"], "setStatus": "claimed"},
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 500}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s1", "target": "e1"},
            {"id": "2", "source": "e1", "target": "d1"},
            {"id": "3", "source": "d1", "target": "c1"},
            {"id": "4", "source": "c1", "target": "u1", "sourceHandle": "true"},
            {"id": "5", "source": "u1", "target": "end"},
        ],
    }

    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="Outreach v1",
        lead_set_id=lead_set.id,
        status="active",
        graph_json=graph,
        auto_enroll_new_leads=True,
        stop_on_reply=False,  # let the condition node branch on reply
        respect_suppression=True,
    )
    db_session.add(auto)
    db_session.commit()

    t0 = datetime(2026, 12, 28, 15, 0)
    with patch(
        "app.marketing.engine.send_for_account",
        return_value=SendResult(
            rfc_message_id="<msg-1@agency.example>",
            provider_message_id="gm-1",
            provider_thread_id="th-1",
        ),
    ):
        res1 = run_automation_batch(db_session, auto, now_utc=t0)

    assert res1["enrolled"] == 2
    enr1 = db_session.execute(
        select(AutomationEnrollment).where(AutomationEnrollment.result_id == lead1.id)
    ).scalar_one()
    assert enr1.status == "waiting"
    assert enr1.current_node_id == "d1"

    suppressed_count = db_session.execute(
        select(AutomationEnrollment).where(AutomationEnrollment.status == "suppressed")
    ).scalars().all()
    assert len(suppressed_count) == 1

    # Verify outbound message rendered tokens
    outbound = db_session.execute(
        select(AutomationMessage).where(AutomationMessage.enrollment_id == enr1.id)
    ).scalar_one()
    assert outbound.subject == "Hi Jane at Alpha Plumbing"
    assert "Austin" in outbound.body_text

    # Already waiting inside delay node with 1h wake time
    assert enr1.next_execute_at == t0 + timedelta(hours=1)
    assert advance_enrollment(db_session, auto, enr1, t0) == "waiting"

    # Reply detected wakes up the enrollment immediately
    assert apply_detected_event(
        db_session,
        outbound=outbound,
        direction="inbound",
        sender_email="alpha@alpha.example",
        subject="Re: Hi Jane at Alpha Plumbing",
        body_text="Sounds great, call me!",
        provider_message_id="gm-2",
        rfc_message_id="<reply-1@alpha.example>",
        in_reply_to="<msg-1@agency.example>",
        occurred_at=t0 + timedelta(minutes=15),
    )

    # Advance after delay -> condition evaluates True -> updates lead -> completes
    final_status = advance_enrollment(db_session, auto, enr1, t0 + timedelta(hours=1, minutes=1))
    assert final_status == "completed"
    db_session.refresh(lead1)
    assert lead1.status == "claimed"
    assert "replied" in (lead1.tags or "")

    # Adding a brand-new lead to the Lead Set auto-enrolls only the new lead
    lead3 = _seed_lead(db_session, test_user, lead_set, name="Gamma HVAC", email="hi@gamma.example")
    new_enrolled = sync_enrollments(db_session, auto, now_utc=t0 + timedelta(hours=2))
    assert new_enrolled == 1
    assert db_session.execute(
        select(AutomationEnrollment).where(AutomationEnrollment.result_id == lead3.id)
    ).scalar_one()
    logs = db_session.execute(
        select(AutomationStepLog).where(AutomationStepLog.automation_id == auto.id)
    ).scalars().all()
    assert len(logs) >= 5


def test_marketing_api_crud_and_lifecycle(
    api_client: TestClient, db_session: Session, test_user: User
) -> None:
    # Config & tokens
    cfg = api_client.get("/api/marketing/config")
    assert cfg.status_code == 200
    assert "googleOAuthConfigured" in cfg.json()

    toks = api_client.get("/api/marketing/tokens")
    assert toks.status_code == 200
    assert any(t["token"] == "decision_maker_first_name" for t in toks.json()["tokens"])

    # Create SMTP account (skip live verify)
    acc_resp = api_client.post(
        "/api/marketing/accounts/smtp",
        json={
            "label": "Pro Mail",
            "provider": "smtp_imap",
            "emailAddress": "outreach@company.example",
            "senderName": "Sales Team",
            "smtpHost": "smtp.company.example",
            "smtpPort": 587,
            "smtpSecurity": "starttls",
            "smtpPassword": "secret-password",
            "verifyOnSave": False,
        },
    )
    assert acc_resp.status_code == 201
    account = acc_resp.json()
    assert "smtpPassword" not in account
    assert account["hasPassword"] is True

    # Create template & preview
    tmpl_resp = api_client.post(
        "/api/marketing/templates",
        json={
            "name": "Intro Email",
            "subject": "Hello {{name}}",
            "bodyText": "Hi {{decision_maker_first_name|there}}!",
        },
    )
    assert tmpl_resp.status_code == 201
    tmpl_id = tmpl_resp.json()["id"]

    prev_resp = api_client.post(
        "/api/marketing/templates/preview",
        json={
            "subject": "Hello {{name}}",
            "bodyText": "Hi {{decision_maker_first_name|there}}!",
            "accountId": account["id"],
        },
    )
    assert prev_resp.status_code == 200
    assert "Acme Plumbing" in prev_resp.json()["subject"]

    # Create Lead Set + lead
    lead_set = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="Test Set")
    db_session.add(lead_set)
    db_session.commit()
    _seed_lead(db_session, test_user, lead_set, name="Beta Roofing", email="info@beta.example")

    # Create Automation, assign graph, start -> pause -> resume -> stop
    auto_resp = api_client.post(
        "/api/marketing/automations",
        json={
            "name": "Roofing Sequence",
            "leadSetId": str(lead_set.id),
            "autoEnrollNewLeads": True,
        },
    )
    assert auto_resp.status_code == 201
    auto_id = auto_resp.json()["id"]

    patch_resp = api_client.patch(
        f"/api/marketing/automations/{auto_id}",
        json={
            "graph": {
                "nodes": [
                    {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                    {
                        "id": "e1",
                        "type": "send_smtp",
                        "position": {"x": 0, "y": 100},
                        "data": {
                            "accountId": account["id"],
                            "subject": "Quick intro",
                            "bodyText": "Hello {{name}}",
                        },
                    },
                    {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
                ],
                "edges": [
                    {"id": "1", "source": "s1", "target": "e1"},
                    {"id": "2", "source": "e1", "target": "end"},
                ],
            }
        },
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["validation"]["valid"] is True

    with patch("app.api.routers.marketing._enqueue_tick"):
        start_resp = api_client.post(f"/api/marketing/automations/{auto_id}/start")
    assert start_resp.status_code == 200
    assert start_resp.json()["status"] == "active"
    assert start_resp.json()["newlyEnrolled"] == 1

    # Account delete blocked while used by active automation
    del_acc = api_client.delete(f"/api/marketing/accounts/{account['id']}")
    assert del_acc.status_code == 409

    # Pause -> Resume -> Stop
    paused = api_client.post(f"/api/marketing/automations/{auto_id}/pause").json()
    assert paused["status"] == "paused"
    with patch("app.api.routers.marketing._enqueue_tick"):
        resumed = api_client.post(f"/api/marketing/automations/{auto_id}/resume").json()
        assert resumed["status"] == "active"
    stopped = api_client.post(f"/api/marketing/automations/{auto_id}/stop").json()
    assert stopped["status"] == "stopped"

    # Now enrollments reflect stopped
    enr_resp = api_client.get(f"/api/marketing/automations/{auto_id}/enrollments")
    assert enr_resp.status_code == 200
    assert enr_resp.json()["items"][0]["status"] == "stopped"

    # Clean delete template, automation, account
    assert api_client.delete(f"/api/marketing/templates/{tmpl_id}").status_code == 204
    assert api_client.delete(f"/api/marketing/automations/{auto_id}").status_code == 204
    assert api_client.delete(f"/api/marketing/accounts/{account['id']}").status_code == 204
