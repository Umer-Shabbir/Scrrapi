"""Unit tests for hardened Update Lead node helpers, execution, validation, and simulator."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

from app.marketing.engine import _execute_single_node_step
from app.marketing.graph import (
    MAX_LEAD_TAGS_LENGTH,
    apply_lead_tag_updates,
    normalize_tag_list,
    validate_graph,
)
from app.marketing.simulator import simulate_workflow
from app.marketing.time_utils import utc_now


def test_normalize_tag_list_handles_csv_lists_whitespace_and_dedupe() -> None:
    assert normalize_tag_list("warm,  VIP ,warm,  hot  lead") == ["warm", "VIP", "hot lead"]
    assert normalize_tag_list(["  alpha ", "beta, gamma", "ALPHA", ""]) == [
        "alpha",
        "beta",
        "gamma",
    ]
    assert normalize_tag_list(None) == []
    assert normalize_tag_list("  ,  , ") == []


def test_apply_lead_tag_updates_ordering_and_whole_tag_cap() -> None:
    csv, added, removed, dropped = apply_lead_tag_updates(
        "cold, existing, Old", ["warm", "EXISTING"], ["COLD", "old"]
    )
    assert csv == "existing, warm"
    assert added == ["warm"]
    assert removed == ["cold", "Old"]
    assert dropped == []

    # 500-char cap drops whole tags rather than slicing mid-tag.
    existing = ", ".join(f"tag{i:03d}" for i in range(60))  # 60*8 - 2 = 478 chars
    capped, c_added, _, c_dropped = apply_lead_tag_updates(
        existing, ["extra_one_long", "extra_two_long", "ok"], []
    )
    assert capped is not None
    assert len(capped) <= MAX_LEAD_TAGS_LENGTH
    assert "extra_one_long" in capped
    assert "extra_two_long" in c_dropped
    assert "extra_two_long" not in c_added
    assert "ok" in capped  # shorter later tag still fits cleanly


def test_update_lead_execution_tracks_actual_changes_and_last_node() -> None:
    auto = SimpleNamespace(id=uuid.uuid4(), name="Update Auto", lead_set_id=None)
    enr = SimpleNamespace(
        id=uuid.uuid4(),
        status="active",
        node_state_json={},
        recipient_email="a@acme.com",
        variant=None,
    )
    lead = SimpleNamespace(
        id=uuid.uuid4(),
        status="open",
        tags="cold, Keep",
        suppressed=False,
    )
    logged: list[dict] = []

    def _fake_log(db, **kwargs):
        logged.append(kwargs)

    with patch("app.marketing.engine._log_step", side_effect=_fake_log):
        res, nxt, handle, state = _execute_single_node_step(
            None,  # type: ignore[arg-type]
            automation=auto,
            enrollment=enr,
            result=lead,
            node_id="u1",
            node={
                "id": "u1",
                "type": "update_lead",
                "data": {
                    "setStatus": "claimed",
                    "addTags": "warm, keep",
                    "removeTags": ["COLD"],
                    "setSuppressed": True,
                },
            },
            outgoing_by_source={"u1": [{"source": "u1", "target": "end"}]},
            score_weights={},
            now_utc=utc_now(),
        )
    assert (res, nxt, handle, state) == ("moved", "end", "default", "active")
    assert lead.status == "claimed"
    assert lead.tags == "Keep, warm"
    assert lead.suppressed is True
    assert enr.node_state_json["last_node"]["type"] == "update_lead"
    assert enr.node_state_json["last_node"]["changes"] == [
        "status=claimed",
        "+tags(warm)",
        "-tags(cold)",
        "suppressed=True",
    ]
    assert logged[-1]["outcome"] == "updated_lead"

    # Re-running same values reports no changes needed cleanly & ignores invalid status/suppressed
    with patch("app.marketing.engine._log_step", side_effect=_fake_log):
        _execute_single_node_step(
            None,  # type: ignore[arg-type]
            automation=auto,
            enrollment=enr,
            result=lead,
            node_id="u1",
            node={
                "id": "u1",
                "type": "update_lead",
                "data": {
                    "setStatus": "bogus",
                    "addTags": ["warm"],
                    "setSuppressed": "not-a-bool",
                },
            },
            outgoing_by_source={"u1": [{"source": "u1", "target": "end"}]},
            score_weights={},
            now_utc=utc_now(),
        )
    assert lead.status == "claimed"
    assert lead.suppressed is True
    assert "no changes needed" in logged[-1]["summary"]


def test_update_lead_graph_validation() -> None:
    def _graph(data):
        return {
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {"id": "u", "type": "update_lead", "position": {"x": 0, "y": 100}, "data": data},
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "u"},
                {"id": "e2", "source": "u", "target": "end"},
            ],
        }

    bad = validate_graph(
        _graph(
            {
                "setStatus": "invalid_state",
                "addTags": ["vip", "warm"],
                "removeTags": ["VIP"],
                "setSuppressed": "yes",
            }
        ),
        {},
    )
    err_msgs = [e["message"] for e in bad["errors"]]
    warn_msgs = [w["message"] for w in bad["warnings"]]
    assert any("invalid lead status" in m.lower() for m in err_msgs)
    assert any("setsuppressed" in m.lower() for m in err_msgs)
    assert any("both add and remove" in m.lower() for m in warn_msgs)

    noop = validate_graph(_graph({"addTags": ["   ", ""], "removeTags": []}), {})
    assert noop["errors"] == []
    assert any("does not change" in w["message"].lower() for w in noop["warnings"])

    good = validate_graph(
        _graph({"setStatus": "closed", "addTags": ["done"], "setSuppressed": False}), {}
    )
    assert good["errors"] == []
    assert good["warnings"] == []


def test_update_lead_simulator_includes_suppressed_flag() -> None:
    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Sim Auto",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json={
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "u",
                    "type": "update_lead",
                    "position": {"x": 0, "y": 100},
                    "data": {"setSuppressed": True},
                },
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "u"},
                {"id": "e2", "source": "u", "target": "end"},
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
    upd_steps = [s for s in sim["trace"] if s["nodeType"] == "update_lead"]
    assert len(upd_steps) == 1
    assert "suppressed=True" in upd_steps[0]["summary"]
