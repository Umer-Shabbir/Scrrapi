"""Unit tests for hardened Google Sheets / Airtable Append node."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx

from app.marketing.graph import validate_graph
from app.marketing.sheets_append import (
    _escape_airtable_formula_value,
    _quote_sheet_tab,
    append_to_airtable,
    append_to_google_sheet,
    build_row_pairs,
)
from app.marketing.simulator import simulate_workflow


def test_quote_sheet_tab_and_airtable_formula_escape() -> None:
    assert _quote_sheet_tab("Sheet1") == "Sheet1"
    assert _quote_sheet_tab("Hot Leads") == "'Hot Leads'"
    assert _quote_sheet_tab("O'Brien's Leads") == "'O''Brien''s Leads'"
    assert _escape_airtable_formula_value("a\\b'c\nd") == "a\\\\b\\'c d"


def test_build_row_pairs_preserves_zero_rating_and_reviews() -> None:
    lead = SimpleNamespace(
        name="Zero Corp",
        email="hi@zero.com",
        phone=None,
        mobile_phone=None,
        website=None,
        category=None,
        decision_maker=None,
        city=None,
        state=None,
        country=None,
        zip_code=None,
        address=None,
        rating=0.0,
        reviews_count=0,
        place_key="pk-0",
        tags=None,
        is_unclaimed=False,
        sentiment_label=None,
        pain_points=None,
        tech_stack=None,
        ai_icebreaker=None,
        facebook=None,
        instagram=None,
        linkedin=None,
        twitter=None,
        youtube=None,
        tiktok=None,
        whatsapp=None,
    )
    headers, values = build_row_pairs(
        lead,
        [
            {"header": "Rating", "value": "{{rating}}"},
            {"header": "Reviews", "value": "{{reviews_count}}"},
        ],
    )
    assert headers == ["Rating", "Reviews"]
    assert values == ["0.0", "0"]


def test_airtable_url_encodes_table_and_surfaces_search_401_429() -> None:
    captured = {}

    def _fake_get_429(url, *, headers, params, timeout):
        captured["url"] = url
        captured["formula"] = params["filterByFormula"]
        return httpx.Response(
            429,
            json={"error": {"message": "Rate limit exceeded"}},
            request=httpx.Request("GET", url),
        )

    with (
        patch("app.marketing.sheets_append.get_messaging_key", return_value="pat_live"),
        patch("app.marketing.sheets_append.httpx.get", side_effect=_fake_get_429),
    ):
        res = append_to_airtable(
            None,  # type: ignore[arg-type]
            base_id="app123",
            table_name="Qualified Leads",
            headers=["Email"],
            values=["o'brien@acme.com"],
            dedupe_by_field="email",
        )
    assert res["ok"] is False
    assert "429" in res["error"] and "Rate limit exceeded" in res["error"]
    assert "Qualified%20Leads" in captured["url"]
    assert captured["formula"] == "{Email}='o\\'brien@acme.com'"


def test_google_sheet_uses_raw_and_case_insensitive_dedupe() -> None:
    mock_values = MagicMock()
    mock_values.get.return_value.execute.return_value = {
        "values": [["Name", "Email"], ["Old Co", "sarah@acme.com"]]
    }
    mock_values.update.return_value.execute.return_value = {}
    mock_sheets = MagicMock()
    mock_sheets.spreadsheets.return_value.values.return_value = mock_values

    with (
        patch("app.marketing.sheets_append._load_google_credentials", return_value=object()),
        patch("googleapiclient.discovery.build", return_value=mock_sheets),
    ):
        res = append_to_google_sheet(
            None,  # type: ignore[arg-type]
            spreadsheet_id_or_url="1AbCdEfGhIjKlMnOpQrStUv",
            sheet_tab="O'Brien Leads",
            headers=["Name", "Email"],
            values=["=CMD|calc", "SARAH@acme.com"],
            dedupe_by_field="email",
            update_on_duplicate=True,
        )
    assert res == {"ok": True, "action": "updated", "row": 2}
    call_kwargs = mock_values.update.call_args.kwargs
    assert call_kwargs["valueInputOption"] == "RAW"
    assert call_kwargs["range"].startswith("'O''Brien Leads'!A2:")


def test_sheets_append_graph_validation_and_simulator() -> None:
    def _graph(sh_data):
        return {
            "nodes": [
                {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "sh",
                    "type": "sheets_append",
                    "position": {"x": 0, "y": 100},
                    "data": sh_data,
                },
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 200}, "data": {}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "sh"},
                {"id": "e2", "source": "sh", "target": "end"},
            ],
        }

    bad = validate_graph(
        _graph(
            {
                "provider": "airtable",
                "airtableBaseId": "bad base/id",
                "airtableTableName": "",
                "dedupeByField": "email",
                "columnMapping": [
                    {"header": "Name", "value": "{{name}}"},
                    {"header": "name", "value": "{{name}}"},
                ],
            }
        ),
        {},
    )
    errs = [e["message"] for e in bad["errors"]]
    warns = [w["message"] for w in bad["warnings"]]
    assert any("base id" in m.lower() for m in errs)
    assert any("table name" in m.lower() for m in errs)
    assert any("duplicate column" in m.lower() for m in warns)
    assert any("dedupe column" in m.lower() for m in warns)

    auto = SimpleNamespace(
        id=uuid.uuid4(),
        name="Sim Sheet",
        lead_set_id=None,
        send_window_enabled=False,
        respect_suppression=True,
        verify_mx_before_send=False,
        graph_json=_graph(
            {
                "provider": "google_sheets",
                "spreadsheetId": "1AbCdEfGhIjKlMnOpQrStUv",
                "sheetTab": "Hot Leads",
                "dedupeByField": "email",
                "updateOnDuplicate": True,
            }
        ),
    )
    lead = SimpleNamespace(id=uuid.uuid4(), name="Acme", email="hi@acme.com", suppressed=False)
    with (
        patch("app.marketing.simulator._load_suppression_entries", return_value=[]),
        patch("app.marketing.simulator.get_score_weights", return_value={}),
    ):
        sim = simulate_workflow(None, auto, lead)  # type: ignore[arg-type]
    assert [s["nodeId"] for s in sim["trace"]] == ["s", "sh", "end"]
    assert sim["trace"][1]["action"] == "would_append"
    assert "Hot Leads" in sim["trace"][1]["summary"]
