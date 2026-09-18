"""Unit tests for hardened Stop / End node validation, execution, and simulator behavior."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

from app.marketing.engine import _execute_single_node_step
from app.marketing.graph import validate_graph
from app.marketing.simulator import simulate_workflow
from app.marketing.time_utils import utc_now


def test_stop_graph_validation_rejects_outgoing_edges_and_skips_batch_errors() -> None:
    bad_graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "end",
                "type": "stop",
                "position": {"x": 0, "y": 100},
                "data": {"batchSize": 0, "batchDelayAmount": -5},
            },
            {"id": "u", "type": "update_lead", "position": {"x": 0, "y": 200}, "data": {}},
        ],
        "edges": [
            {"id": "e1", "source": "s", "target": "end"},
            {"id": "e2", "source": "end", "target": "u"},
        ],
    }
    res = validate_graph(bad_graph, {})
    msgs = [e["message"] for e in res["errors"]]
    assert any("cannot have outgoing connections" in m.lower() for m in msgs)
    assert not any("batch" in m.lower() for m in msgs)

    good_graph = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 100}, "data": {}},
        ],
        "edges": [{"id": "e1", "source": "s", "target": "end"}],
    }
    ok = validate_graph(good_graph, {})
    assert ok["valid"] is True
    assert ok["errors"] == []


def test_stop_execution_trims_label_clears_schedule_and_records_last_node() -> None:
    auto = SimpleNamespace(id=uuid.uuid4(), name="Stop Auto", lead_set_id=None)
    enr = SimpleNamespace(
        id=uuid.uuid4(),
        status="active",
        current_node_id="end",
        next_execute_at=utc_now(),
        completed_at=None,
        updated_at=None,
        node_state_json={"existing": True},
    )
    logged: list[dict] = []

    with patch("app.marketing.engine._log_step", side_effect=lambda _db, **kw: logged.append(kw)):
        out = _execute_single_node_step(
            None,  # type: ignore[arg-type]
            automation=auto,
            enrollment=enr,
            result=SimpleNamespace(id=uuid.uuid4()),
            node_id="end",
            node={"id": "end", "type": "stop", "data": {"label": "   "}},
            outgoing_by_source={},
            score_weights={},
            now_utc=utc_now(),
        )
    assert out == ("terminal", None, "", "completed")
    assert enr.status == "completed"
    assert enr.next_execute_at is None
    assert enr.completed_at is not None
    assert enr.node_state_json["existing"] is True
    assert enr.node_state_json["last_node"] == {
        "id": "end",
        "type": "stop",
        "outcome": "completed",
        "summary": "Completed sequence",
    }
    assert logged[-1]["outcome"] == "completed"
    assert logged[-1]["summary"] == "Completed sequence"


def test_stop_simulator_omits_batch_note_and_halts_on_custom_label() -> None:
    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Sim Stop",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "end",
                    "type": "stop",
                    "position": {"x": 0, "y": 100},
                    "data": {"label": "Qualified Exit"},
                },
                {
                    "id": "u",
                    "type": "update_lead",
                    "position": {"x": 0, "y": 200},
                    "data": {"addTags": ["should_not_run"]},
                },
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "end"},
                {"id": "e2", "source": "end", "target": "u"},
            ],
        },
    )
    lead = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme",
        email="hi@acme.com",
        suppressed=False,
        status="open",
        tags=None,
    )
    with (
        patch("app.marketing.simulator._load_suppression_entries", return_value=[]),
        patch("app.marketing.simulator.get_score_weights", return_value={}),
    ):
        sim = simulate_workflow(None, auto, lead)  # type: ignore[arg-type]

    assert [s["nodeId"] for s in sim["trace"]] == ["s", "end"]
    stop_step = sim["trace"][-1]
    assert stop_step["action"] == "completed"
    assert "Qualified Exit" in stop_step["summary"]
    assert "batchNote" not in stop_step
