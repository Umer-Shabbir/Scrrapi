"""Tests for dynamic parent-aware Condition rules and evaluations."""

from __future__ import annotations

import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import AppBase
from app.db.models.job import Job
from app.db.models.marketing import Automation, AutomationEnrollment, AutomationMessage
from app.db.models.result import Result
from app.db.models.user import User
from app.marketing.conditions import allowed_rules_for_parents
from app.marketing.engine import evaluate_condition
from app.marketing.graph import validate_graph
from app.marketing.time_utils import utc_now


def _setup_db() -> tuple[Session, User, Automation, AutomationEnrollment, Result]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    AppBase.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    user = User(id=uuid.uuid4(), email="c@local.test", password_hash="x", role="owner")
    job = Job(id=uuid.uuid4(), source="google", status="done", created_by=user.id)
    res = Result(
        id=uuid.uuid4(),
        job_id=job.id,
        name="Acme",
        email="info@acme.example",
        city="Austin",
        rating=4.5,
        reviews_count=55,
        sentiment_label="Positive",
        is_unclaimed=True,
        tags="vip, no-ssl",
    )
    auto = Automation(id=uuid.uuid4(), owner_id=user.id, name="Cond Test")
    enr = AutomationEnrollment(
        id=uuid.uuid4(),
        automation_id=auto.id,
        result_id=res.id,
        dedupe_key="k",
        status="active",
        variant="b",
        replied_at=utc_now(),
        node_state_json={
            "last_node": {
                "id": "w1",
                "type": "webhook",
                "outcome": "webhook_sent",
                "ok": True,
                "statusCode": 201,
                "responseText": '{"matched": true, "plan": "pro"}',
            }
        },
    )
    db.add_all([user, job, res, auto, enr])
    db.flush()
    db.add(
        AutomationMessage(
            automation_id=auto.id,
            enrollment_id=enr.id,
            node_id="e1",
            direction="outbound",
            recipient_email="info@acme.example",
            subject="Intro",
            body_text="Hi",
            status="sent",
        )
    )
    db.add(
        AutomationMessage(
            automation_id=auto.id,
            enrollment_id=enr.id,
            node_id="e1",
            direction="inbound",
            recipient_email="me@agency.example",
            sender_email="info@acme.example",
            subject="Re: Intro",
            body_text="Very interested, please send pricing!",
            status="replied",
        )
    )
    db.commit()
    return db, user, auto, enr, res


def test_allowed_rules_adapt_to_parent_nodes() -> None:
    wh = allowed_rules_for_parents(["webhook"])["rules"]
    assert "webhook_status_equals" in wh and "has_replied" not in wh

    mail = allowed_rules_for_parents(["send_gmail"])["rules"]
    assert "reply_contains" in mail and "not_replied" in mail and "webhook_succeeded" not in mail

    audit = allowed_rules_for_parents(["site_audit"])["rules"]
    assert "site_audit_has_issue" in audit and "site_audit_passed" in audit

    union = allowed_rules_for_parents(["send_gmail", "webhook"])["rules"]
    assert "reply_contains" in union and "webhook_succeeded" in union


def test_evaluate_all_new_condition_rules() -> None:
    db, _user, _auto, enr, res = _setup_db()
    try:
        assert evaluate_condition(
            {"ruleType": "reply_contains", "value": "pricing"}, enr, res, db=db
        )
        assert not evaluate_condition({"ruleType": "not_replied"}, enr, res, db=db)
        assert evaluate_condition({"ruleType": "emails_sent_gte", "value": "1"}, enr, res, db=db)
        assert evaluate_condition({"ruleType": "webhook_succeeded"}, enr, res, db=db)
        assert evaluate_condition(
            {"ruleType": "webhook_status_equals", "value": "201"}, enr, res, db=db
        )
        assert evaluate_condition(
            {"ruleType": "webhook_response_contains", "value": '"plan": "pro"'}, enr, res, db=db
        )
        assert evaluate_condition({"ruleType": "email_is_generic"}, enr, res, db=db)
        assert not evaluate_condition({"ruleType": "email_is_personal"}, enr, res, db=db)
        assert evaluate_condition(
            {"ruleType": "site_audit_has_issue", "value": "no-ssl"}, enr, res, db=db
        )
        assert not evaluate_condition({"ruleType": "site_audit_passed"}, enr, res, db=db)
        assert evaluate_condition({"ruleType": "in_variant", "value": "b"}, enr, res, db=db)
        assert evaluate_condition({"ruleType": "reviews_gte", "value": "50"}, enr, res, db=db)
        assert evaluate_condition(
            {"ruleType": "sentiment_equals", "value": "Positive"}, enr, res, db=db
        )
        assert evaluate_condition({"ruleType": "is_unclaimed"}, enr, res, db=db)
        assert evaluate_condition({"ruleType": "tag_not_contains", "value": "blocked"}, enr, res)
        assert evaluate_condition({"ruleType": "field_empty", "field": "website"}, enr, res)
        assert evaluate_condition(
            {"ruleType": "field_equals", "field": "city", "value": "austin"}, enr, res
        )
    finally:
        db.close()


def test_graph_validates_new_condition_rules() -> None:
    graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "c",
                "type": "condition",
                "position": {"x": 0, "y": 100},
                "data": {"ruleType": "reply_contains", "value": ""},
            },
        ],
        "edges": [{"id": "1", "source": "s", "target": "c"}],
    }
    res = validate_graph(graph, {}, has_lead_set=True)
    assert res["valid"] is False
    assert any("value" in e["message"].lower() for e in res["errors"])


def test_condition_hardening_webhook_scope_mx_branch_allowlist_and_reply_history() -> None:
    db, _user, auto, enr, res = _setup_db()
    try:
        # 1) webhook_succeeded must NOT false-match a send_gmail last_node ok=True
        enr.node_state_json = {"last_node": {"id": "e1", "type": "send_gmail", "ok": True}}
        assert not evaluate_condition({"ruleType": "webhook_succeeded"}, enr, res, db=db)
        assert not evaluate_condition({"ruleType": "webhook_failed"}, enr, res, db=db)

        # 2) mx_valid / mx_invalid trust verify_email_mx's recorded branch directly
        # (even if a disposable domain has valid DNS MX records)
        enr.node_state_json = {
            "last_node": {"id": "m1", "type": "verify_email_mx", "branch": "invalid"}
        }
        assert not evaluate_condition({"ruleType": "mx_valid"}, enr, res, db=db)
        assert evaluate_condition({"ruleType": "mx_invalid"}, enr, res, db=db)

        # 3) reply_contains searches earlier inbound replies, not just the latest one
        db.add(
            AutomationMessage(
                automation_id=auto.id,
                enrollment_id=enr.id,
                node_id="e1",
                direction="inbound",
                recipient_email="me@agency.example",
                sender_email="info@acme.example",
                subject="Re: Intro",
                body_text="Thanks!",
                status="replied",
                sent_at=utc_now(),
            )
        )
        db.commit()
        assert evaluate_condition(
            {"ruleType": "reply_contains", "value": "pricing"}, enr, res, db=db
        )

        # 4) Disallowed internal attributes rejected by field allowlist
        assert not evaluate_condition(
            {"ruleType": "has_field", "field": "job_id"}, enr, res, db=db
        )
        assert not evaluate_condition(
            {"ruleType": "field_contains", "field": "__dict__", "value": "a"}, enr, res, db=db
        )
    finally:
        db.close()

    # 5) Graph validation catches non-numeric value, bad field, and negative waitForReplyHours
    bad_graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "c1",
                "type": "condition",
                "position": {"x": 0, "y": 100},
                "data": {"ruleType": "rating_gte", "value": "abc", "waitForReplyHours": -2},
            },
            {
                "id": "c2",
                "type": "condition",
                "position": {"x": 0, "y": 200},
                "data": {"ruleType": "has_field", "field": "job_id"},
            },
        ],
        "edges": [
            {"id": "1", "source": "s", "target": "c1"},
            {"id": "2", "source": "s", "target": "c2"},
        ],
    }
    vres = validate_graph(bad_graph, {}, has_lead_set=True)
    assert vres["valid"] is False
    msgs = " ".join(e["message"] or "" for e in vres["errors"]).lower()
    assert "number" in msgs
    assert "negative" in msgs
    assert "unsupported lead field" in msgs
