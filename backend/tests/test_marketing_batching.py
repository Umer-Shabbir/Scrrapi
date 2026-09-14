"""Tests for per-node batching, post-batch cooldown, backpressure, and FIFO outbox buffers."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.lead_identity import compute_dedupe_key
from app.db.base import AppBase
from app.db.models.job import Job
from app.db.models.lead_set import LeadSet, LeadSetMember
from app.db.models.marketing import (
    Automation,
    AutomationEnrollment,
    AutomationStepLog,
    EmailAccount,
)
from app.db.models.result import Result
from app.db.models.user import User
from app.marketing.batching import compute_node_queue_telemetry, get_queue_meta
from app.marketing.engine import run_automation_batch
from app.marketing.graph import index_graph, validate_graph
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
def test_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email="batch@local.test",
        password_hash="hashed",
        role="owner",
    )
    db_session.add(user)
    db_session.commit()
    return user


def _seed_leads(
    db: Session,
    user: User,
    lead_set: LeadSet,
    names: list[str],
    base_time: datetime,
) -> list[Result]:
    job = Job(id=uuid.uuid4(), source="google", status="done", created_by=user.id)
    db.add(job)
    db.flush()
    out: list[Result] = []
    for i, name in enumerate(names):
        res = Result(
            id=uuid.uuid4(),
            job_id=job.id,
            name=name,
            email=f"{name.lower().replace(' ', '')}@example.com",
            city="Austin",
            status="open",
            scraped_at=base_time + timedelta(seconds=i),
        )
        db.add(res)
        db.flush()
        db.add(
            LeadSetMember(
                id=uuid.uuid4(),
                lead_set_id=lead_set.id,
                result_id=res.id,
                dedupe_key=compute_dedupe_key(res),
                added_at=base_time + timedelta(seconds=i),
            )
        )
        out.append(res)
    db.commit()
    return out


def _steps_for_node(db: Session, auto_id: uuid.UUID, node_id: str) -> list[str]:
    rows = db.execute(
        select(AutomationStepLog, AutomationEnrollment, Result)
        .join(AutomationEnrollment, AutomationEnrollment.id == AutomationStepLog.enrollment_id)
        .join(Result, Result.id == AutomationEnrollment.result_id)
        .where(
            AutomationStepLog.automation_id == auto_id,
            AutomationStepLog.node_id == node_id,
        )
        .order_by(AutomationStepLog.created_at.asc(), Result.scraped_at.asc())
    ).all()
    return [r.name for _log, _enr, r in rows]


def test_single_node_accepts_one_batch_then_serves_delay(
    db_session: Session, test_user: User
) -> None:
    t0 = datetime(2026, 12, 29, 8, 0, 0)
    ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="Batch Set")
    db_session.add(ls)
    db_session.commit()
    _seed_leads(db_session, test_user, ls, ["L1", "L2", "L3", "L4", "L5"], t0)

    graph = {
        "nodes": [
            {
                "id": "s1",
                "type": "start",
                "position": {"x": 0, "y": 0},
                "data": {"batchSize": 10, "batchDelayAmount": 0, "batchDelayUnit": "seconds"},
            },
            {
                "id": "u1",
                "type": "update_lead",
                "position": {"x": 0, "y": 100},
                "data": {
                    "addTags": ["step1"],
                    "batchSize": 2,
                    "batchDelayAmount": 30,
                    "batchDelayUnit": "seconds",
                },
            },
            {
                "id": "end",
                "type": "stop",
                "position": {"x": 0, "y": 200},
                "data": {"batchSize": 10},
            },
        ],
        "edges": [
            {"id": "e1", "source": "s1", "target": "u1"},
            {"id": "e2", "source": "u1", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="Single Node Batch",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    # t=0s: u1 processes ONLY L1, L2 then enters 30s cooldown
    run_automation_batch(db_session, auto, now_utc=t0)
    assert _steps_for_node(db_session, auto.id, "u1") == ["L1", "L2"]

    nodes_by_id, _ = index_graph(graph)
    tel = compute_node_queue_telemetry(db_session, auto, nodes_by_id, t0)
    assert tel["u1"]["status"] == "cooldown"
    assert tel["u1"]["cooldownRemainingS"] == 30
    assert tel["u1"]["inboxCount"] == 0
    assert tel["s1"]["inboxCount"] == 3
    assert tel["s1"]["outboxCount"] == 0
    assert tel["s1"]["batchSize"] == 0

    # t=29s: still cooling down, must NOT accept next batch
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=29))
    assert _steps_for_node(db_session, auto.id, "u1") == ["L1", "L2"]

    # t=30s: cooldown ended, processes L3, L4 and cools down again
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=30))
    assert _steps_for_node(db_session, auto.id, "u1") == ["L1", "L2", "L3", "L4"]

    # t=60s: processes final lead L5 and completes all 5
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=60))
    assert _steps_for_node(db_session, auto.id, "u1") == ["L1", "L2", "L3", "L4", "L5"]
    completed = db_session.execute(
        select(AutomationEnrollment).where(
            AutomationEnrollment.automation_id == auto.id,
            AutomationEnrollment.status == "completed",
        )
    ).scalars().all()
    assert len(completed) == 5


def test_parent_sets_batches_aside_fifo_while_child_is_busy(
    db_session: Session, test_user: User
) -> None:
    """Exact scenario:
    Start -> Node A (batch=2, delay=10s) -> Node B (batch=2, delay=60s) -> Stop.
    A keeps accepting & processing new batches every 10s, setting completed batches
    aside in FIFO order while B cools down. When B opens up, B gets the FIRSTLY done
    batch first.
    """
    t0 = datetime(2026, 12, 29, 9, 0, 0)
    ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="FIFO Pipeline")
    db_session.add(ls)
    db_session.commit()
    _seed_leads(db_session, test_user, ls, ["L1", "L2", "L3", "L4", "L5"], t0)

    graph = {
        "nodes": [
            {
                "id": "s1",
                "type": "start",
                "position": {"x": 0, "y": 0},
                "data": {"batchSize": 10, "batchDelayAmount": 0, "batchDelayUnit": "seconds"},
            },
            {
                "id": "A",
                "type": "update_lead",
                "position": {"x": 0, "y": 100},
                "data": {
                    "addTags": ["a_done"],
                    "batchSize": 2,
                    "batchDelayAmount": 10,
                    "batchDelayUnit": "seconds",
                },
            },
            {
                "id": "B",
                "type": "update_lead",
                "position": {"x": 0, "y": 200},
                "data": {
                    "addTags": ["b_done"],
                    "batchSize": 2,
                    "batchDelayAmount": 60,
                    "batchDelayUnit": "seconds",
                },
            },
            {
                "id": "end",
                "type": "stop",
                "position": {"x": 0, "y": 300},
                "data": {"batchSize": 10},
            },
        ],
        "edges": [
            {"id": "1", "source": "s1", "target": "A"},
            {"id": "2", "source": "A", "target": "B"},
            {"id": "3", "source": "B", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="FIFO Backpressure Test",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    # t=0s: A runs [L1, L2], B accepts [L1, L2] and enters 60s cooldown
    run_automation_batch(db_session, auto, now_utc=t0)
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2"]
    assert _steps_for_node(db_session, auto.id, "B") == ["L1", "L2"]

    # t=10s: A's cooldown done; B is STILL cooling! A takes [L3, L4] & sets aside in outbox
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=10))
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2", "L3", "L4"]
    assert _steps_for_node(db_session, auto.id, "B") == ["L1", "L2"]

    # t=20s: A's cooldown done; B is STILL cooling! A takes [L5] & sets aside BEHIND [L3, L4]
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=20))
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2", "L3", "L4", "L5"]
    assert _steps_for_node(db_session, auto.id, "B") == ["L1", "L2"]

    nodes_by_id, _ = index_graph(graph)
    tel = compute_node_queue_telemetry(db_session, auto, nodes_by_id, t0 + timedelta(seconds=20))
    assert tel["A"]["outboxCount"] == 3
    assert tel["A"]["outboxBatches"] == 2
    assert tel["B"]["inboxCount"] == 3
    assert tel["B"]["inboxBatches"] == 2
    assert tel["B"]["status"] == "cooldown"

    # Confirm queued batches preserve strictly increasing FIFO sequence numbers
    waiting_at_b = db_session.execute(
        select(AutomationEnrollment, Result)
        .join(Result, Result.id == AutomationEnrollment.result_id)
        .where(
            AutomationEnrollment.automation_id == auto.id,
            AutomationEnrollment.current_node_id == "B",
        )
    ).all()
    seq_by_name = {r.name: int(get_queue_meta(e)["batchSeq"]) for e, r in waiting_at_b}
    assert seq_by_name["L3"] == seq_by_name["L4"]
    assert seq_by_name["L3"] < seq_by_name["L5"]

    # t=60s: B opens up! Receives FIRSTLY done batch [L3, L4] ONLY
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=60))
    assert _steps_for_node(db_session, auto.id, "B") == ["L1", "L2", "L3", "L4"]

    # t=120s: B opens up again! Receives [L5]
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=120))
    assert _steps_for_node(db_session, auto.id, "B") == ["L1", "L2", "L3", "L4", "L5"]


def test_mismatched_batch_sizes_and_live_delay_shortening(
    db_session: Session, test_user: User
) -> None:
    t0 = datetime(2026, 12, 29, 10, 0, 0)
    ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="Mismatch")
    db_session.add(ls)
    db_session.commit()
    _seed_leads(db_session, test_user, ls, ["L1", "L2", "L3", "L4"], t0)

    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {"batchSize": 4}},
            {
                "id": "A",
                "type": "update_lead",
                "position": {"x": 0, "y": 100},
                "data": {"addTags": ["a"], "batchSize": 4, "batchDelayAmount": 0},
            },
            {
                "id": "B",
                "type": "update_lead",
                "position": {"x": 0, "y": 200},
                "data": {
                    "addTags": ["b"],
                    "batchSize": 2,
                    "batchDelayAmount": 1,
                    "batchDelayUnit": "hours",
                },
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 300}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s1", "target": "A"},
            {"id": "2", "source": "A", "target": "B"},
            {"id": "3", "source": "B", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="Mismatch Test",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    # A processes all 4; B only accepts first 2 and enters 1h cooldown
    run_automation_batch(db_session, auto, now_utc=t0)
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2", "L3", "L4"]
    assert _steps_for_node(db_session, auto.id, "B") == ["L1", "L2"]

    # User edits B's delay down from 1 hour to 5 seconds -> immediately unblocks at t+10s
    updated_graph = dict(auto.graph_json)
    updated_nodes = [dict(n) for n in updated_graph["nodes"]]
    for n in updated_nodes:
        if n["id"] == "B":
            n["data"] = {**n["data"], "batchDelayAmount": 5, "batchDelayUnit": "seconds"}
    updated_graph["nodes"] = updated_nodes
    auto.graph_json = updated_graph
    db_session.commit()

    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=10))
    assert _steps_for_node(db_session, auto.id, "B") == ["L1", "L2", "L3", "L4"]


def test_branching_blocked_child_does_not_block_sibling(
    db_session: Session, test_user: User
) -> None:
    t0 = datetime(2026, 12, 29, 11, 0, 0)
    ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="Branch Set")
    db_session.add(ls)
    db_session.commit()
    leads = _seed_leads(db_session, test_user, ls, ["T1", "F1", "T2", "F2"], t0)
    leads[0].tags = "vip"
    leads[2].tags = "vip"
    db_session.commit()

    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {"batchSize": 4}},
            {
                "id": "c1",
                "type": "condition",
                "position": {"x": 0, "y": 100},
                "data": {"ruleType": "tag_contains", "value": "vip", "batchSize": 4},
            },
            {
                "id": "vip_node",
                "type": "update_lead",
                "position": {"x": -100, "y": 200},
                "data": {
                    "addTags": ["vip_handled"],
                    "batchSize": 1,
                    "batchDelayAmount": 60,
                    "batchDelayUnit": "seconds",
                },
            },
            {
                "id": "std_node",
                "type": "update_lead",
                "position": {"x": 100, "y": 200},
                "data": {
                    "addTags": ["std_handled"],
                    "batchSize": 10,
                    "batchDelayAmount": 0,
                },
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 300}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s1", "target": "c1"},
            {"id": "2", "source": "c1", "target": "vip_node", "sourceHandle": "true"},
            {"id": "3", "source": "c1", "target": "std_node", "sourceHandle": "false"},
            {"id": "4", "source": "vip_node", "target": "end"},
            {"id": "5", "source": "std_node", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="Branch Backpressure",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    run_automation_batch(db_session, auto, now_utc=t0)
    # vip_node accepted only T1 and cooled down; T2 held in outbox
    assert _steps_for_node(db_session, auto.id, "vip_node") == ["T1"]
    # std_node is NOT blocked by vip_node and processed both F1 & F2 immediately
    assert _steps_for_node(db_session, auto.id, "std_node") == ["F1", "F2"]

    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=60))
    assert _steps_for_node(db_session, auto.id, "vip_node") == ["T1", "T2"]


def test_validate_graph_checks_batch_settings() -> None:
    bad_graph = {
        "nodes": [
            {
                "id": "s1",
                "type": "start",
                "position": {"x": 0, "y": 0},
                "data": {
                    # Legacy/stray batch settings on Start are ignored (not validated)
                    "batchSize": 0,
                    "batchDelayAmount": -5,
                    "batchDelayUnit": "weeks",
                },
            },
            {
                "id": "u1",
                "type": "update_lead",
                "position": {"x": 0, "y": 100},
                "data": {
                    "batchSize": 0,
                    "batchDelayAmount": -5,
                    "batchDelayUnit": "weeks",
                    "batchDelayJitterMin": 10,
                    "batchDelayJitterMax": 2,
                    "maxOutboxBatches": -1,
                    "backpressureMode": "invalid_mode",
                    "batchItemTimeoutMinutes": -3,
                },
            },
        ],
        "edges": [{"id": "e1", "source": "s1", "target": "u1"}],
    }
    res = validate_graph(bad_graph, {}, has_lead_set=True)
    assert res["valid"] is False
    # All errors must belong to worker node u1, never Start node s1
    assert all(e["nodeId"] != "s1" for e in res["errors"])
    msgs = " ".join(e["message"] for e in res["errors"])
    assert "Batch size" in msgs
    assert "cannot be negative" in msgs
    assert "unit" in msgs
    assert "jitter" in msgs.lower()
    assert "outbox" in msgs.lower()
    assert "Backpressure" in msgs
    assert "timeout" in msgs.lower()


def test_max_outbox_batches_and_strict_wait_backpressure(
    db_session: Session, test_user: User
) -> None:
    """Verify both `maxOutboxBatches` cap and `strict_wait` pause upstream pulling."""
    t0 = datetime(2026, 12, 29, 12, 0, 0)
    ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="BP Set")
    db_session.add(ls)
    db_session.commit()
    _seed_leads(db_session, test_user, ls, ["L1", "L2", "L3", "L4"], t0)

    # Case 1: A has backpressureMode="strict_wait" and B cools for 60s
    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {"batchSize": 10}},
            {
                "id": "A",
                "type": "update_lead",
                "position": {"x": 0, "y": 100},
                "data": {
                    "addTags": ["a"],
                    "batchSize": 1,
                    "batchDelayAmount": 5,
                    "batchDelayUnit": "seconds",
                    "backpressureMode": "strict_wait",
                },
            },
            {
                "id": "B",
                "type": "update_lead",
                "position": {"x": 0, "y": 200},
                "data": {
                    "addTags": ["b"],
                    "batchSize": 1,
                    "batchDelayAmount": 60,
                    "batchDelayUnit": "seconds",
                },
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 300}, "data": {}},
        ],
        "edges": [
            {"id": "e1", "source": "s1", "target": "A"},
            {"id": "e2", "source": "A", "target": "B"},
            {"id": "e3", "source": "B", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="Strict Wait Test",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    # t=0: A processes L1, B accepts L1 and cools 60s
    run_automation_batch(db_session, auto, now_utc=t0)
    assert _steps_for_node(db_session, auto.id, "A") == ["L1"]
    assert _steps_for_node(db_session, auto.id, "B") == ["L1"]

    # t=10s: A runs L2 -> B is cooling so L2 sits in A's outbox
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=10))
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2"]

    # t=20s: A's outbox is NOT empty -> strict_wait BLOCKS A from taking L3!
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=20))
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2"]

    nodes_by_id, _ = index_graph(graph)
    tel = compute_node_queue_telemetry(db_session, auto, nodes_by_id, t0 + timedelta(seconds=20))
    assert tel["A"]["status"] == "blocked"
    assert tel["A"]["blockReason"] == "backpressure_strict"

    # Case 2: Switch A to outbox mode with maxOutboxBatches=2 -> blocks at 2 held batches
    g2 = dict(auto.graph_json)
    g2_nodes = [dict(n) for n in g2["nodes"]]
    for n in g2_nodes:
        if n["id"] == "A":
            n["data"] = {**n["data"], "backpressureMode": "outbox", "maxOutboxBatches": 2}
    g2["nodes"] = g2_nodes
    auto.graph_json = g2
    db_session.commit()

    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=25))
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2", "L3"]

    # Now A holds 2 batches (L2, L3) -> maxOutboxBatches=2 blocks L4 until B drains one
    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=35))
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2", "L3"]


def test_jitter_cooldown_preserved_across_ticks(
    db_session: Session, test_user: User
) -> None:
    from app.marketing.batching import effective_cooldown_until, get_node_batch_settings

    t0 = datetime(2026, 12, 29, 13, 0, 0)
    ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="Jitter")
    db_session.add(ls)
    db_session.commit()
    _seed_leads(db_session, test_user, ls, ["L1", "L2"], t0)

    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {"batchSize": 10}},
            {
                "id": "A",
                "type": "update_lead",
                "position": {"x": 0, "y": 100},
                "data": {
                    "addTags": ["j"],
                    "batchSize": 1,
                    "batchDelayAmount": 10,
                    "batchDelayUnit": "seconds",
                    "batchDelayJitterMin": 5,
                    "batchDelayJitterMax": 15,
                },
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s1", "target": "A"},
            {"id": "2", "source": "A", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="Jitter Test",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    run_automation_batch(db_session, auto, now_utc=t0)
    applied = auto.node_runtime_json["A"]["appliedCooldownSeconds"]
    assert 15.0 <= applied <= 25.0

    cfg = get_node_batch_settings(graph["nodes"][1]["data"], node_type="update_lead")
    cd = effective_cooldown_until(
        auto.node_runtime_json["A"], cfg.delay_delta, jitter_max_s=cfg.jitter_max_s
    )
    assert cd is not None
    assert (cd - t0).total_seconds() == pytest.approx(applied, abs=0.05)


def test_send_gmail_retry_in_batch_holds_node_and_timeout_unblocks(
    db_session: Session, test_user: User
) -> None:
    """When one lead in a send_gmail batch hits account min_send_interval_s, the node
    stays `processing` until it completes OR times out via `batchItemTimeoutMinutes`.
    """
    from unittest.mock import patch

    from app.marketing.crypto import encrypt_json
    from app.marketing.mailers import SendResult

    t0 = datetime(2026, 12, 29, 14, 0, 0)
    ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="Retry Hold")
    db_session.add(ls)
    acc = EmailAccount(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        label="Slow Sender",
        provider="gmail_oauth",
        email_address="sender@agency.example",
        status="connected",
        credentials_encrypted=encrypt_json({"access_token": "tok", "refresh_token": "ref"}),
        daily_send_limit=50,
        min_send_interval_s=300,  # 5 min interval between sends
    )
    db_session.add(acc)
    db_session.commit()
    _seed_leads(db_session, test_user, ls, ["L1", "L2", "L3"], t0)

    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {"batchSize": 10}},
            {
                "id": "e1",
                "type": "send_gmail",
                "position": {"x": 0, "y": 100},
                "data": {
                    "accountId": str(acc.id),
                    "subject": "Hi {{name}}",
                    "bodyText": "Test",
                    "batchSize": 2,
                    "batchDelayAmount": 10,
                    "batchDelayUnit": "seconds",
                    "batchItemTimeoutMinutes": 2,
                },
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s1", "target": "e1"},
            {"id": "2", "source": "e1", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="Retry Timeout Test",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    with patch(
        "app.marketing.engine.send_for_account",
        return_value=SendResult(rfc_message_id="<m1@x>", provider_message_id="p1"),
    ):
        run_automation_batch(db_session, auto, now_utc=t0)

    nodes_by_id, _ = index_graph(graph)
    tel = compute_node_queue_telemetry(db_session, auto, nodes_by_id, t0)
    # L1 sent, L2 hit min_send_interval_s -> stays in_batch, L3 still waiting in Start pool!
    assert tel["e1"]["status"] == "processing"
    assert tel["e1"]["inBatchCount"] == 1
    assert tel["e1"]["inboxCount"] == 0
    assert tel["s1"]["inboxCount"] == 1

    # At t+3min (> 2m timeout), L2 is quarantined with batch_timeout so batch closes
    res = run_automation_batch(db_session, auto, now_utc=t0 + timedelta(minutes=3))
    assert res["timedOut"] == 1
    enr_l2 = db_session.execute(
        select(AutomationEnrollment)
        .join(Result, Result.id == AutomationEnrollment.result_id)
        .where(AutomationEnrollment.automation_id == auto.id, Result.name == "L2")
    ).scalar_one()
    assert enr_l2.status == "failed"
    assert "Timed out waiting in batch" in (enr_l2.last_error or "")


def test_node_control_apis_and_edge_queues(db_session: Session, test_user: User) -> None:
    from fastapi.testclient import TestClient

    from app.api.deps import get_app_db, get_current_user
    from app.main import app

    def _override_db():
        yield db_session

    def _override_user():
        return test_user

    app.dependency_overrides[get_app_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app)
        t0 = utc_now()
        ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="API Queue Set")
        db_session.add(ls)
        db_session.commit()
        _seed_leads(db_session, test_user, ls, ["L1", "L2", "L3"], t0)

        graph = {
            "nodes": [
                {
                    "id": "s1",
                    "type": "start",
                    "position": {"x": 0, "y": 0},
                    "data": {},
                },
                {
                    "id": "A",
                    "type": "update_lead",
                    "position": {"x": 0, "y": 100},
                    "data": {
                        "addTags": ["done"],
                        "batchSize": 1,
                        "batchDelayAmount": 10,
                        "batchDelayUnit": "seconds",
                    },
                },
                {
                    "id": "B",
                    "type": "update_lead",
                    "position": {"x": 0, "y": 200},
                    "data": {
                        "addTags": ["done_b"],
                        "batchSize": 1,
                        "batchDelayAmount": 300,
                        "batchDelayUnit": "seconds",
                    },
                },
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 300}, "data": {}},
            ],
            "edges": [
                {"id": "edge-s-a", "source": "s1", "target": "A"},
                {"id": "edge-a-b", "source": "A", "target": "B"},
                {"id": "edge-b-end", "source": "B", "target": "end"},
            ],
        }
        auto = Automation(
            id=uuid.uuid4(),
            owner_id=test_user.id,
            name="Control APIs",
            lead_set_id=ls.id,
            status="active",
            graph_json=graph,
        )
        db_session.add(auto)
        db_session.commit()

        # t=0s: A pulls L1 -> B pulls L1 & cools 300s; L2 & L3 remain in Start pool
        run_automation_batch(db_session, auto, now_utc=t0)
        # t=10s: A pulls L2 -> B is cooling, so L2 sits in A's outbox on edge-a-b; L3 in Start pool
        run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=10))

        detail = client.get(f"/api/marketing/automations/{auto.id}").json()
        assert "edge-s-a" not in detail["edgeQueues"]
        assert detail["edgeQueues"]["edge-a-b"] == {"count": 1, "batches": 1}
        assert detail["nodeRuntime"]["s1"]["inboxCount"] == 1
        assert detail["nodeRuntime"]["s1"]["outboxCount"] == 0
        assert detail["nodeRuntime"]["A"]["status"] == "cooldown"

        q_resp = client.get(f"/api/marketing/automations/{auto.id}/nodes/s1/queues")
        assert q_resp.status_code == 200
        assert len(q_resp.json()["inbox"]) == 1

        pause_resp = client.post(f"/api/marketing/automations/{auto.id}/nodes/A/toggle-pause")
        assert pause_resp.status_code == 200
        assert pause_resp.json()["paused"] is True
        assert pause_resp.json()["nodeRuntime"]["A"]["status"] == "paused"

        unpause_resp = client.post(f"/api/marketing/automations/{auto.id}/nodes/A/toggle-pause")
        assert unpause_resp.json()["paused"] is False

        reset_resp = client.post(f"/api/marketing/automations/{auto.id}/nodes/A/reset-cooldown")
        assert reset_resp.status_code == 200
        assert reset_resp.json()["nodeRuntime"]["A"]["status"] == "idle"
    finally:
        app.dependency_overrides.clear()


def test_start_ignores_batch_size_and_delay_and_supports_pause(
    db_session: Session, test_user: User
) -> None:
    """The 2nd node pulls directly from Start using its own batch size & delay,
    completely ignoring any leftover batchSize/delay on Start. Pausing Start stops
    further pulling until Start is resumed.
    """
    t0 = datetime(2026, 12, 29, 15, 0, 0)
    ls = LeadSet(id=uuid.uuid4(), owner_id=test_user.id, name="Pull From Start")
    db_session.add(ls)
    db_session.commit()
    _seed_leads(db_session, test_user, ls, ["L1", "L2", "L3", "L4", "L5"], t0)

    graph = {
        "nodes": [
            {
                "id": "s1",
                "type": "start",
                "position": {"x": 0, "y": 0},
                "data": {
                    # Legacy values that must be ignored completely
                    "batchSize": 1,
                    "batchDelayAmount": 999,
                    "batchDelayUnit": "hours",
                },
            },
            {
                "id": "A",
                "type": "update_lead",
                "position": {"x": 0, "y": 100},
                "data": {
                    "addTags": ["pulled"],
                    "batchSize": 3,
                    "batchDelayAmount": 15,
                    "batchDelayUnit": "seconds",
                },
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
        ],
        "edges": [
            {"id": "e1", "source": "s1", "target": "A"},
            {"id": "e2", "source": "A", "target": "end"},
        ],
    }
    auto = Automation(
        id=uuid.uuid4(),
        owner_id=test_user.id,
        name="Start Pure Pool Test",
        lead_set_id=ls.id,
        status="active",
        graph_json=graph,
    )
    db_session.add(auto)
    db_session.commit()

    # t=0s: A pulls 3 leads immediately (ignores Start's batchSize=1 and delay=999h)
    res0 = run_automation_batch(db_session, auto, now_utc=t0)
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2", "L3"]
    # nextWakeAt points to A's 15s cooldown even though remaining leads sit in Start's pool
    assert res0["nextWakeAt"] is not None
    wake = datetime.fromisoformat(res0["nextWakeAt"])
    assert wake == t0 + timedelta(seconds=15)

    nodes_by_id, _ = index_graph(graph)
    tel = compute_node_queue_telemetry(db_session, auto, nodes_by_id, t0)
    assert tel["s1"]["status"] == "idle"
    assert tel["s1"]["batchSize"] == 0
    assert tel["s1"]["inboxCount"] == 2
    assert tel["s1"]["outboxCount"] == 0
    assert tel["s1"]["totalBatchesProcessed"] == 0

    # Pause Start -> even after A's cooldown finishes, A does NOT pull L4, L5
    rt = dict(auto.node_runtime_json or {})
    rt["s1"] = {**(rt.get("s1") or {}), "paused": True, "status": "paused"}
    auto.node_runtime_json = rt
    db_session.commit()

    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=20))
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2", "L3"]

    # Resume Start -> A pulls L4, L5
    rt = dict(auto.node_runtime_json or {})
    rt["s1"] = {**(rt.get("s1") or {}), "paused": False, "status": "idle"}
    auto.node_runtime_json = rt
    db_session.commit()

    run_automation_batch(db_session, auto, now_utc=t0 + timedelta(seconds=25))
    assert _steps_for_node(db_session, auto.id, "A") == ["L1", "L2", "L3", "L4", "L5"]


def test_smart_defaults_by_node_type() -> None:
    from app.marketing.batching import DEFAULT_BATCH_BY_NODE_TYPE, get_node_batch_settings

    assert "start" not in DEFAULT_BATCH_BY_NODE_TYPE
    assert get_node_batch_settings({}, node_type="send_gmail").batch_size == 5
    assert get_node_batch_settings({}, node_type="send_gmail").delay_amount == 60.0
    assert get_node_batch_settings({}, node_type="deep_crawl").batch_size == 3
    assert get_node_batch_settings({}, node_type="clean_data").batch_size == 25

