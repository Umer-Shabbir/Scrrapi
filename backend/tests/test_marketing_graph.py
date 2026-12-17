"""Unit tests for Marketing workflow graph validation."""

from __future__ import annotations

from app.marketing.graph import default_graph, validate_graph

ACCOUNTS = {
    "acc-gmail-oauth": "gmail_oauth",
    "acc-gmail-smtp": "gmail_smtp",
    "acc-smtp": "smtp_imap",
}


def test_default_graph_is_valid_with_lead_set() -> None:
    res = validate_graph(default_graph(), ACCOUNTS, has_lead_set=True)
    assert res["valid"] is True
    assert res["errors"] == []


def test_valid_branching_graph_passes() -> None:
    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "e1",
                "type": "send_gmail",
                "position": {"x": 0, "y": 100},
                "data": {"accountId": "acc-gmail-oauth", "subject": "Hi", "bodyText": "Hello"},
            },
            {
                "id": "d1",
                "type": "delay",
                "position": {"x": 0, "y": 200},
                "data": {"amount": 2, "unit": "days"},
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
                "data": {"addTags": ["replied"]},
            },
            {
                "id": "e2",
                "type": "send_smtp",
                "position": {"x": 100, "y": 400},
                "data": {"accountId": "acc-smtp", "subject": "Follow-up", "bodyText": "Bump"},
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 500}, "data": {}},
        ],
        "edges": [
            {"id": "1", "source": "s1", "target": "e1"},
            {"id": "2", "source": "e1", "target": "d1"},
            {"id": "3", "source": "d1", "target": "c1"},
            {"id": "4", "source": "c1", "target": "u1", "sourceHandle": "true"},
            {"id": "5", "source": "c1", "target": "e2", "sourceHandle": "false"},
            {"id": "6", "source": "u1", "target": "end"},
            {"id": "7", "source": "e2", "target": "end"},
        ],
    }
    res = validate_graph(graph, ACCOUNTS, has_lead_set=True)
    assert res["valid"] is True
    assert res["errors"] == []


def test_rejects_provider_mismatch_and_zero_delay_cycle() -> None:
    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "e1",
                "type": "send_gmail",
                "position": {"x": 0, "y": 100},
                "data": {"accountId": "acc-smtp", "subject": "Hi", "bodyText": "Body"},
            },
            {
                "id": "u1",
                "type": "update_lead",
                "position": {"x": 0, "y": 200},
                "data": {"addTags": ["loop"]},
            },
        ],
        "edges": [
            {"id": "1", "source": "s1", "target": "e1"},
            {"id": "2", "source": "e1", "target": "u1"},
            {"id": "3", "source": "u1", "target": "e1"},
        ],
    }
    res = validate_graph(graph, ACCOUNTS, has_lead_set=True)
    assert res["valid"] is False
    msgs = " ".join(e["message"] for e in res["errors"])
    assert "Gmail" in msgs
    assert "Cycle detected" in msgs


def test_warns_on_unreachable_node_and_missing_lead_set() -> None:
    graph = {
        "nodes": [
            {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {"id": "orphan", "type": "stop", "position": {"x": 200, "y": 200}, "data": {}},
        ],
        "edges": [],
    }
    res = validate_graph(graph, ACCOUNTS, has_lead_set=False)
    assert res["valid"] is False
    assert any("Lead Set" in e["message"] for e in res["errors"])
    assert any("reachable" in w["message"] for w in res["warnings"])
