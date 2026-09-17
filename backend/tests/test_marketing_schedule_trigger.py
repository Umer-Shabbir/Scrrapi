"""Unit tests for hardened Schedule / Cron Trigger validation, ownership, dedupe, and simulation."""

from __future__ import annotations

import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import AppBase
from app.db.models.job import Job
from app.db.models.lead_set import LeadSet, LeadSetMember
from app.db.models.marketing import Automation, AutomationEnrollment
from app.db.models.result import Result
from app.db.models.user import User
from app.marketing.batching import compute_node_queue_telemetry
from app.marketing.engine import (
    _lead_matches_schedule_filter,
    _make_schedule_dedupe_key,
    sync_schedule_triggers,
)
from app.marketing.graph import validate_graph
from app.marketing.simulator import simulate_workflow


def _make_memory_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AppBase.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _make_lead(job_id, **overrides) -> Result:
    defaults = dict(
        id=uuid.uuid4(),
        job_id=job_id,
        place_key=f"pk-{uuid.uuid4()}",
        name="Acme",
        category="Plumber",
        email="hi@acme.com",
        website="http://acme.com",
        status="open",
        tags="local, no-ssl",
        is_unclaimed=False,
        suppressed=False,
    )
    defaults.update(overrides)
    return Result(**defaults)


def test_schedule_trigger_graph_validation_comprehensive() -> None:
    def _graph(data, *, extra_edge_into=False):
        nodes = [
            {
                "id": "sched-1",
                "type": "schedule_trigger",
                "position": {"x": 0, "y": 0},
                "data": data,
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 100}, "data": {}},
        ]
        edges = [{"id": "e1", "source": "sched-1", "target": "end"}]
        if extra_edge_into:
            nodes.append(
                {"id": "u", "type": "update_lead", "position": {"x": 0, "y": -100}, "data": {}}
            )
            edges.append({"id": "e2", "source": "u", "target": "sched-1"})
        return {"nodes": nodes, "edges": edges}

    bad = validate_graph(
        _graph(
            {
                "cronExpression": "0 9 * * * *",  # 6 fields, not 5
                "timezone": "Mars/Phobos",
                "leadSetId": "not-a-uuid",
                "filterRule": "status_equals",
                "filterValue": "bogus_status",
                "batchLimit": 20000,
            },
            extra_edge_into=True,
        ),
        {},
        has_lead_set=True,
    )
    err_msgs = [e["message"] for e in bad["errors"]]
    warn_msgs = [w["message"] for w in bad["warnings"]]
    assert any("5-field cron" in m.lower() for m in err_msgs)
    assert any("unknown timezone" in m.lower() for m in err_msgs)
    assert any("leadsetid" in m.lower() for m in err_msgs)
    assert any("invalid status filter" in m.lower() for m in err_msgs)
    assert any("batch limit" in m.lower() for m in err_msgs)
    assert any("incoming edges" in m.lower() for m in warn_msgs)

    bad_filter = validate_graph(
        _graph({"cronExpression": "0 9 * * 1", "filterRule": "bogus_rule"}),
        {},
        has_lead_set=True,
    )
    assert any("invalid schedule filter rule" in e["message"].lower() for e in bad_filter["errors"])

    bad_score = validate_graph(
        _graph(
            {
                "cronExpression": "0 9 * * 1",
                "filterRule": "score_gte",
                "filterValue": "nan",
            }
        ),
        {},
        has_lead_set=True,
    )
    assert any("finite number" in e["message"].lower() for e in bad_score["errors"])

    good = validate_graph(
        _graph(
            {
                "cronExpression": "0 9 * * 1",
                "timezone": "America/New_York",
                "leadSetId": str(uuid.uuid4()),
                "filterRule": "has_tag",
                "filterValue": "vip",
                "batchLimit": 250,
            }
        ),
        {},
        has_lead_set=False,
    )
    assert good["valid"] is True, good["errors"]


def test_schedule_filter_unknown_rule_fails_closed_and_dedupe_avoids_collisions() -> None:
    lead = SimpleNamespace(
        tags="vip",
        website="https://acme.com",
        email="hi@acme.com",
        phone=None,
        mobile_phone=None,
        is_unclaimed=False,
        status="open",
        whatsapp=None,
    )
    assert _lead_matches_schedule_filter(lead, "nonexistent_rule", "", None) is False
    assert _lead_matches_schedule_filter(lead, "score_gte", "nan", None) is False
    assert _lead_matches_schedule_filter(lead, "status_equals", "", None) is False

    prefix = "x" * 120
    k1 = _make_schedule_dedupe_key("sched-1", f"{prefix}AAA", bucket="202612300900")
    k2 = _make_schedule_dedupe_key("sched-1", f"{prefix}BBB", bucket="202612300900")
    assert len(k1) <= 128 and len(k2) <= 128
    assert k1 != k2


def test_sync_schedule_triggers_blocks_cross_owner_lead_set_and_targets_node_id() -> None:
    db = _make_memory_db()
    try:
        owner = User(id=uuid.uuid4(), email="owner@example.com", password_hash="x")
        other = User(id=uuid.uuid4(), email="other@example.com", password_hash="x")
        job = Job(id=uuid.uuid4(), created_by=owner.id, source="google", status="done")
        ls_owner = LeadSet(id=uuid.uuid4(), owner_id=owner.id, name="Owner Set")
        ls_other = LeadSet(id=uuid.uuid4(), owner_id=other.id, name="Other Set")
        lead_owner = _make_lead(job.id, place_key="pk-owner")
        lead_other = _make_lead(job.id, place_key="pk-other")
        db.add_all([owner, other, job, ls_owner, ls_other, lead_owner, lead_other])
        db.flush()
        db.add_all(
            [
                LeadSetMember(lead_set_id=ls_owner.id, result_id=lead_owner.id, dedupe_key="pk-1"),
                LeadSetMember(lead_set_id=ls_other.id, result_id=lead_other.id, dedupe_key="pk-2"),
            ]
        )
        auto = Automation(
            id=uuid.uuid4(),
            owner_id=owner.id,
            name="Multi Trigger Auto",
            status="active",
            graph_json={
                "nodes": [
                    {
                        "id": "sched-other",
                        "type": "schedule_trigger",
                        "position": {"x": 0, "y": 0},
                        "data": {"cronExpression": "0 9 * * 1", "leadSetId": str(ls_other.id)},
                    },
                    {
                        "id": "sched-own",
                        "type": "schedule_trigger",
                        "position": {"x": 200, "y": 0},
                        "data": {"cronExpression": "0 9 * * 1", "leadSetId": str(ls_owner.id)},
                    },
                    {"id": "end", "type": "stop", "position": {"x": 100, "y": 150}, "data": {}},
                ],
                "edges": [
                    {"id": "e1", "source": "sched-other", "target": "end"},
                    {"id": "e2", "source": "sched-own", "target": "end"},
                ],
            },
        )
        db.add(auto)
        db.commit()

        now = datetime(2026, 12, 30, 9, 0, 0)
        # Cross-owner leadSetId must be blocked with lastError recorded
        blocked = sync_schedule_triggers(db, auto, now_utc=now, force=True, node_id="sched-other")
        assert blocked == 0
        assert auto.node_runtime_json["sched-other"]["lastError"]
        assert "not accessible" in auto.node_runtime_json["sched-other"]["lastError"].lower()

        # Targeting sched-own enrolls only owner's lead and clears lastError
        enrolled = sync_schedule_triggers(db, auto, now_utc=now, force=True, node_id="sched-own")
        assert enrolled == 1
        assert auto.node_runtime_json["sched-own"]["lastError"] is None
        assert auto.node_runtime_json["sched-own"]["lastEnrolledCount"] == 1
        rows = db.execute(select(AutomationEnrollment)).scalars().all()
        assert [r.result_id for r in rows] == [lead_owner.id]

        # Telemetry surfaces nextRunAt, lastRunAt, lastEnrolledCount, lastError
        from app.marketing.graph import index_graph

        nodes_by_id, _ = index_graph(auto.graph_json or {})
        tel = compute_node_queue_telemetry(db, auto, nodes_by_id, now_utc=now)
        assert tel["sched-other"]["lastError"] is not None
        assert tel["sched-own"]["lastEnrolledCount"] == 1
        assert tel["sched-own"]["nextRunAt"] is not None
    finally:
        db.close()


def test_simulator_supports_standalone_schedule_trigger_and_filter_skip() -> None:
    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Standalone Sched",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json={
            "nodes": [
                {
                    "id": "sched-1",
                    "type": "schedule_trigger",
                    "position": {"x": 0, "y": 0},
                    "data": {
                        "cronExpression": "0 9 * * 1",
                        "filterRule": "has_tag",
                        "filterValue": "vip",
                    },
                },
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 100}, "data": {}},
            ],
            "edges": [{"id": "e1", "source": "sched-1", "target": "end"}],
        },
    )
    matching = SimpleNamespace(
        id=uuid.uuid4(), name="VIP", email="vip@acme.com", suppressed=False, tags="vip"
    )
    non_matching = SimpleNamespace(
        id=uuid.uuid4(), name="Norm", email="n@acme.com", suppressed=False, tags="cold"
    )
    with (
        patch("app.marketing.simulator._load_suppression_entries", return_value=[]),
        patch("app.marketing.simulator.get_score_weights", return_value={}),
    ):
        sim_ok = simulate_workflow(None, auto, matching)  # type: ignore[arg-type]
        sim_skip = simulate_workflow(None, auto, non_matching)  # type: ignore[arg-type]

    assert sim_ok["ok"] is True
    assert [s["nodeId"] for s in sim_ok["trace"]] == ["sched-1", "end"]
    assert sim_ok["trace"][0]["action"] == "entered"
    assert "batchNote" not in sim_ok["trace"][0]

    assert sim_skip["ok"] is True
    assert [s["nodeId"] for s in sim_skip["trace"]] == ["sched-1"]
    assert sim_skip["trace"][0]["action"] == "skipped"
