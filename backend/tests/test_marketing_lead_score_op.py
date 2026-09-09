"""Unit tests for hardened Lead Score / Math Operation node."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

from app.marketing.graph import validate_graph
from app.marketing.score_ops import MAX_REASON_LENGTH, apply_lead_score_op
from app.marketing.simulator import simulate_workflow


def _lead(**kw):
    defaults = dict(
        id=uuid.uuid4(),
        name="Acme",
        email="hi@acme.com",
        phone="555-1234",
        mobile_phone=None,
        website="https://acme.com",
        rating=4.5,
        reviews_count=20,
        decision_maker=None,
        linkedin=None,
        facebook=None,
        instagram=None,
        twitter=None,
        youtube=None,
        tiktok=None,
        whatsapp=None,
        is_unclaimed=False,
        sentiment_label=None,
        pain_points=None,
        tech_stack=None,
        tags=None,
        status="open",
        suppressed=False,
        score_delta=0,
        score_adjustment_reasons=[],
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def test_apply_lead_score_op_handles_invalid_op_nan_zero_and_set_delta_reasons() -> None:
    lead = _lead(
        score_delta=15,
        score_adjustment_reasons=[{"nodeId": "n1", "delta": 15, "reason": "old"}],
    )

    # Unknown operation fails closed (must NOT silently add points)
    bad = apply_lead_score_op(lead, {"operation": "multiply", "points": 50}, node_id="n2")
    assert bad["outcome"] == "skipped" and bad["applied"] is False
    assert lead.score_delta == 15

    # NaN / inf / 0-point add do not crash and skip cleanly
    r_nan = apply_lead_score_op(lead, {"operation": "add", "points": float("nan")}, node_id="n2")
    assert r_nan["outcome"] == "skipped" and lead.score_delta == 15

    r_inf = apply_lead_score_op(lead, {"operation": "add", "points": float("inf")}, node_id="n2")
    assert r_inf["outcome"] == "skipped" and lead.score_delta == 15

    # set_delta replaces stale adjustment reasons and caps reason length
    long_reason = "r" * 200
    r_set = apply_lead_score_op(
        lead, {"operation": "set_delta", "points": 5, "reason": long_reason}, node_id="n3"
    )
    assert r_set["outcome"] == "enriched"
    assert lead.score_delta == 5
    assert len(lead.score_adjustment_reasons) == 1
    assert lead.score_adjustment_reasons[0]["nodeId"] == "n3"
    assert len(lead.score_adjustment_reasons[0]["reason"]) == MAX_REASON_LENGTH

    # set_delta to 0 clears reasons list cleanly
    r_zero = apply_lead_score_op(lead, {"operation": "set_delta", "points": 0}, node_id="n3")
    assert r_zero["newDelta"] == 0
    assert lead.score_adjustment_reasons == []


def test_lead_score_op_graph_validation_and_simulator() -> None:
    def _graph(sc_data):
        return {
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "sc",
                    "type": "lead_score_op",
                    "position": {"x": 0, "y": 100},
                    "data": sc_data,
                },
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "sc"},
                {"id": "e2", "source": "sc", "target": "end"},
            ],
        }

    bad_nan = validate_graph(_graph({"operation": "add", "points": "nan"}), {})
    assert any("finite number" in e["message"].lower() for e in bad_nan["errors"])

    warn_neg = validate_graph(_graph({"operation": "add", "points": -15}), {})
    assert warn_neg["valid"] is True
    assert any("absolute value" in w["message"].lower() for w in warn_neg["warnings"])

    warn_zero = validate_graph(_graph({"operation": "subtract", "points": 0}), {})
    assert any("no-op" in w["message"].lower() for w in warn_zero["warnings"])

    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Sim Score",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json=_graph({"operation": "add", "points": 12}),
    )
    lead = _lead(score_delta=5)
    with (
        patch("app.marketing.simulator._load_suppression_entries", return_value=[]),
        patch("app.marketing.simulator.get_score_weights", return_value={}),
    ):
        sim = simulate_workflow(None, auto, lead)  # type: ignore[arg-type]
    assert [s["nodeId"] for s in sim["trace"]] == ["s", "sc", "end"]
    assert sim["trace"][1]["action"] == "would_score"
    assert "+12" in sim["trace"][1]["summary"]
    assert lead.score_delta == 5  # simulator never mutates lead
