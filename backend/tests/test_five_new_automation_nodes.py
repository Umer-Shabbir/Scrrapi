"""Tests for the 5 new automation nodes:
schedule_trigger, send_whatsapp, social_dm, sheets_append, lead_score_op.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from unittest.mock import MagicMock, patch

from app.db.models.result import Result
from app.marketing.conditions import RULES_BY_PARENT_TYPE
from app.marketing.engine import _lead_matches_schedule_filter
from app.marketing.graph import NODE_TYPES, validate_graph
from app.marketing.score_ops import apply_lead_score_op
from app.marketing.sheets_append import (
    append_to_airtable,
    build_row_pairs,
    extract_spreadsheet_id,
    parse_column_mapping,
)
from app.marketing.social_dm import resolve_social_target
from app.marketing.whatsapp import (
    extract_whatsapp_phone,
    is_opt_out_text,
    normalize_phone_digits,
    parse_meta_webhook_events,
    parse_twilio_webhook_event,
    verify_meta_signature,
)
from app.scraping.common.lead_score import lead_score


def _make_lead(**overrides) -> Result:
    defaults = dict(
        id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        name="Acme Dental",
        email="owner@acmedental.example",
        phone="+1 (512) 555-0100",
        mobile_phone="+1 512 555 0199",
        website="http://acmedental.example",
        city="Austin",
        state="TX",
        category="Dentist",
        rating=4.8,
        reviews_count=42,
        status="open",
        tags="no-ssl, local",
        score_delta=0,
        score_adjustment_reasons=[],
    )
    defaults.update(overrides)
    return Result(**defaults)


def test_all_five_nodes_registered():
    expected = {
        "schedule_trigger",
        "send_whatsapp",
        "social_dm",
        "sheets_append",
        "lead_score_op",
    }
    assert expected.issubset(set(NODE_TYPES))
    for ntype in expected:
        assert ntype in RULES_BY_PARENT_TYPE


def test_lead_score_op_add_dedupe_subtract_reset():
    lead = _make_lead()
    base = lead_score(lead)["value"]

    r1 = apply_lead_score_op(
        lead,
        {"operation": "add", "points": 15, "reason": "personal email", "dedupePerNode": True},
        node_id="n-score-1",
    )
    assert r1["outcome"] == "enriched"
    assert lead.score_delta == 15
    assert lead_score(lead)["value"] == min(100, base + 15)
    assert any("personal email (+15)" in s for s in lead_score(lead)["reasons"])

    # Dedupe prevents double counting on re-runs
    r_dup = apply_lead_score_op(
        lead,
        {"operation": "add", "points": 15, "reason": "personal email", "dedupePerNode": True},
        node_id="n-score-1",
    )
    assert r_dup["outcome"] == "skipped"
    assert lead.score_delta == 15

    r_sub = apply_lead_score_op(
        lead,
        {"operation": "subtract", "points": 20, "reason": "no ssl", "dedupePerNode": True},
        node_id="n-score-2",
    )
    assert r_sub["outcome"] == "enriched"
    assert lead.score_delta == -5
    assert lead_score(lead)["value"] == max(0, base - 5)

    r_set = apply_lead_score_op(
        lead,
        {"operation": "set_delta", "points": 12, "reason": "override"},
        node_id="n-score-3",
    )
    assert r_set["newDelta"] == 12

    r_recalc = apply_lead_score_op(lead, {"operation": "recalculate"}, node_id="n-score-4")
    assert r_recalc["outcome"] == "enriched"
    assert r_recalc["newScore"] == min(100, base + 12)

    r_reset = apply_lead_score_op(lead, {"operation": "reset_delta"}, node_id="n-score-5")
    assert r_reset["newDelta"] == 0
    assert lead.score_delta == 0
    assert lead.score_adjustment_reasons == []


def test_schedule_trigger_validation_standalone():
    graph = {
        "nodes": [
            {
                "id": "sched-1",
                "type": "schedule_trigger",
                "position": {"x": 0, "y": 0},
                "data": {"cronExpression": "0 9 * * 1", "leadSetId": str(uuid.uuid4())},
            },
            {
                "id": "audit-1",
                "type": "site_audit",
                "position": {"x": 0, "y": 150},
                "data": {"slowThresholdMs": 2500},
            },
            {"id": "stop-1", "type": "stop", "position": {"x": 0, "y": 300}, "data": {}},
        ],
        "edges": [
            {"id": "e1", "source": "sched-1", "target": "audit-1"},
            {"id": "e2", "source": "audit-1", "target": "stop-1"},
        ],
    }
    res = validate_graph(graph, {}, has_lead_set=False)
    assert res["valid"] is True, res["errors"]

    bad_graph = {
        "nodes": [
            {
                "id": "sched-1",
                "type": "schedule_trigger",
                "position": {"x": 0, "y": 0},
                "data": {"cronExpression": "not-a-cron", "leadSetId": str(uuid.uuid4())},
            }
        ],
        "edges": [],
    }
    bad_res = validate_graph(bad_graph, {}, has_lead_set=False)
    assert bad_res["valid"] is False


def test_schedule_trigger_filters():
    lead = _make_lead(is_unclaimed=True, whatsapp="https://wa.me/15125550177")
    assert _lead_matches_schedule_filter(lead, "all", "", None) is True
    assert _lead_matches_schedule_filter(lead, "missing_ssl", "", None) is True
    assert _lead_matches_schedule_filter(lead, "has_tag", "local", None) is True
    assert _lead_matches_schedule_filter(lead, "not_has_tag", "vip", None) is True
    assert _lead_matches_schedule_filter(lead, "is_unclaimed", "", None) is True
    assert _lead_matches_schedule_filter(lead, "has_whatsapp", "", None) is True
    assert _lead_matches_schedule_filter(lead, "missing_email", "", None) is False
    assert _lead_matches_schedule_filter(lead, "score_gte", "10", None) is True


def test_whatsapp_helpers_and_webhooks():
    assert normalize_phone_digits("https://wa.me/15125550123") == "15125550123"
    assert (
        normalize_phone_digits("https://api.whatsapp.com/send?phone=447700900123&text=hi")
        == "447700900123"
    )
    assert normalize_phone_digits("whatsapp:+15125550123") == "15125550123"
    assert normalize_phone_digits("123") is None

    lead = _make_lead(whatsapp="https://wa.me/15125550177")
    phone, src = extract_whatsapp_phone(lead)
    assert phone == "+15125550177"
    assert src == "whatsapp"

    lead_no_wa = _make_lead(whatsapp=None, mobile_phone="+1 512 555 0199")
    phone2, src2 = extract_whatsapp_phone(lead_no_wa)
    assert phone2 == "+15125550199"
    assert src2 == "mobile_phone"

    assert is_opt_out_text("STOP") is True
    assert is_opt_out_text("unsubscribe please") is True
    assert is_opt_out_text("Interested, call me tomorrow") is False

    raw = b'{"test":1}'
    secret = "mysecret"
    good_sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    assert verify_meta_signature(raw, good_sig, secret) is True
    assert verify_meta_signature(raw, "sha256=bad", secret) is False

    meta_events = parse_meta_webhook_events(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"display_phone_number": "15550001111"},
                                "messages": [
                                    {
                                        "id": "wamid.123",
                                        "from": "15125550177",
                                        "type": "text",
                                        "text": {"body": "Yes interested!"},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
    )
    assert len(meta_events) == 1
    assert meta_events[0]["from_phone"] == "+15125550177"
    assert meta_events[0]["body"] == "Yes interested!"

    tw_event = parse_twilio_webhook_event(
        {
            "From": "whatsapp:+15125550177",
            "To": "whatsapp:+14155238886",
            "Body": "STOP",
            "MessageSid": "SM1",
        }
    )
    assert tw_event is not None
    assert tw_event["from_phone"] == "+15125550177"
    assert tw_event["body"] == "STOP"


def test_social_dm_resolution():
    lead = _make_lead(
        linkedin=None,
        instagram="https://instagram.com/acmedental",
        facebook="https://facebook.com/acmedental",
    )
    plat, url = resolve_social_target(lead, "auto")
    assert plat == "instagram"
    assert url == "https://instagram.com/acmedental"

    plat_fb, url_fb = resolve_social_target(lead, "facebook")
    assert plat_fb == "facebook"
    assert url_fb == "https://facebook.com/acmedental"


def test_sheets_and_airtable_helpers():
    assert (
        extract_spreadsheet_id("https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms/edit#gid=0")
        == "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
    )
    assert extract_spreadsheet_id("bad") is None

    lead = _make_lead(place_key="pk-123")
    headers, values = build_row_pairs(
        lead,
        [{"header": "Business", "value": "{{name}}"}, {"header": "Score", "value": "{{score}}"}],
    )
    assert headers == ["Business", "Score"]
    assert values[0] == "Acme Dental"
    assert int(values[1]) >= 0
    assert len(parse_column_mapping(None)) >= 5

    fake_db = MagicMock()
    with (
        patch("app.marketing.sheets_append.get_messaging_key", return_value="pat123"),
        patch("app.marketing.sheets_append.httpx.get") as mock_get,
        patch("app.marketing.sheets_append.httpx.patch") as mock_patch,
    ):
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"records": [{"id": "rec1"}]}
        )
        mock_patch.return_value = MagicMock(
            status_code=200, content=b"{}", json=lambda: {"id": "rec1"}
        )
        res = append_to_airtable(
            fake_db,
            base_id="app123",
            table_name="Leads",
            headers=["email", "name"],
            values=["owner@acmedental.example", "Acme Dental"],
            dedupe_by_field="email",
            update_on_duplicate=True,
        )
        assert res["ok"] is True
        assert res["action"] == "updated"
        assert res["recordId"] == "rec1"


def test_validate_new_worker_nodes():
    base = {
        "nodes": [
            {"id": "s", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            {
                "id": "wa",
                "type": "send_whatsapp",
                "position": {"x": 0, "y": 100},
                "data": {"provider": "meta", "messageMode": "text", "bodyText": "Hi {{name}}"},
            },
            {
                "id": "dm",
                "type": "social_dm",
                "position": {"x": 0, "y": 200},
                "data": {
                    "dmMode": "api_with_task_fallback",
                    "platform": "auto",
                    "messageText": "Hey!",
                },
            },
            {
                "id": "sh",
                "type": "sheets_append",
                "position": {"x": 0, "y": 300},
                "data": {
                    "provider": "airtable",
                    "airtableBaseId": "app1",
                    "airtableTableName": "Leads",
                },
            },
            {
                "id": "sc",
                "type": "lead_score_op",
                "position": {"x": 0, "y": 400},
                "data": {"operation": "add", "points": 20, "reason": "verified"},
            },
            {"id": "end", "type": "stop", "position": {"x": 0, "y": 500}, "data": {}},
        ],
        "edges": [
            {"id": "e1", "source": "s", "target": "wa"},
            {"id": "e2", "source": "wa", "target": "dm"},
            {"id": "e3", "source": "dm", "target": "sh"},
            {"id": "e4", "source": "sh", "target": "sc"},
            {"id": "e5", "source": "sc", "target": "end"},
        ],
    }
    res = validate_graph(base, {}, has_lead_set=True)
    assert res["valid"] is True, res["errors"]


def test_five_nodes_end_to_end_and_apis():
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.api.deps import get_app_db, get_current_user
    from app.db.base import AppBase
    from app.db.models.job import Job
    from app.db.models.lead_set import LeadSet, LeadSetMember
    from app.db.models.marketing import (
        Automation,
        AutomationEnrollment,
        AutomationMessage,
        FollowUpTask,
    )
    from app.db.models.user import User
    from app.main import app
    from app.marketing.engine import run_automation_batch, sync_schedule_triggers
    from app.marketing.time_utils import utc_now

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    AppBase.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine)
    db = session_local()

    try:
        user = User(
            id=uuid.uuid4(),
            email="tester@example.com",
            password_hash="x",
            role="owner",
        )
        job = Job(id=uuid.uuid4(), created_by=user.id, source="google", status="done")
        lead_set = LeadSet(id=uuid.uuid4(), owner_id=user.id, name="No SSL Leads")
        lead = _make_lead(
            job_id=job.id,
            whatsapp="https://wa.me/15125550177",
            linkedin="https://linkedin.com/company/acme-dental",
            tags="no-ssl",
            place_key="pk-e2e-1",
        )
        db.add_all([user, job, lead_set, lead])
        db.flush()
        db.add(
            LeadSetMember(
                lead_set_id=lead_set.id,
                result_id=lead.id,
                dedupe_key="pk-e2e-1",
            )
        )
        db.commit()

        graph = {
            "nodes": [
                {
                    "id": "sched",
                    "type": "schedule_trigger",
                    "position": {"x": 0, "y": 0},
                    "data": {
                        "cronExpression": "0 9 * * 1",
                        "leadSetId": str(lead_set.id),
                        "filterRule": "missing_ssl",
                        "allowReenroll": True,
                    },
                },
                {
                    "id": "score",
                    "type": "lead_score_op",
                    "position": {"x": 0, "y": 100},
                    "data": {"operation": "add", "points": 15, "reason": "target niche"},
                },
                {
                    "id": "wa",
                    "type": "send_whatsapp",
                    "position": {"x": 0, "y": 200},
                    "data": {"provider": "meta", "messageMode": "text", "bodyText": "Hi {{name}}"},
                },
                {
                    "id": "dm",
                    "type": "social_dm",
                    "position": {"x": 0, "y": 300},
                    "data": {
                        "dmMode": "task",
                        "platform": "linkedin",
                        "taskTitle": "DM {{name}}",
                        "messageText": "Loved {{name}}!",
                    },
                },
                {
                    "id": "sh",
                    "type": "sheets_append",
                    "position": {"x": 0, "y": 400},
                    "data": {
                        "provider": "airtable",
                        "airtableBaseId": "appXYZ",
                        "airtableTableName": "Leads",
                    },
                },
                {"id": "end", "type": "stop", "position": {"x": 0, "y": 500}, "data": {}},
            ],
            "edges": [
                {"id": "e1", "source": "sched", "target": "score"},
                {"id": "e2", "source": "score", "target": "wa"},
                {"id": "e3", "source": "wa", "target": "dm"},
                {"id": "e4", "source": "dm", "target": "sh"},
                {"id": "e5", "source": "sh", "target": "end"},
            ],
        }
        auto = Automation(
            id=uuid.uuid4(),
            owner_id=user.id,
            name="E2E 5 Nodes",
            status="active",
            auto_enroll_new_leads=False,
            graph_json=graph,
        )
        db.add(auto)
        db.commit()

        enrolled = sync_schedule_triggers(db, auto, now_utc=utc_now(), force=True)
        assert enrolled == 1

        wa_mock = {
            "ok": True,
            "skipped": False,
            "provider": "meta",
            "provider_message_id": "wamid.e2e.1",
            "error": None,
        }
        with (
            patch("app.marketing.engine.send_whatsapp_for_node", return_value=wa_mock),
            patch(
                "app.marketing.sheets_append.get_messaging_key",
                return_value="pat_test",
            ),
            patch("app.marketing.sheets_append.httpx.post") as mock_airtable,
        ):
            mock_airtable.return_value = MagicMock(
                status_code=200, content=b"{}", json=lambda: {"id": "rec_e2e"}
            )
            run_automation_batch(db, auto, now_utc=utc_now())

        db.refresh(lead)
        assert lead.score_delta == 15

        enr = db.execute(
            select(AutomationEnrollment).where(AutomationEnrollment.automation_id == auto.id)
        ).scalar_one()
        assert enr.status == "completed"

        wa_msgs = db.execute(
            select(AutomationMessage).where(AutomationMessage.channel == "whatsapp")
        ).scalars().all()
        assert len(wa_msgs) == 1
        assert wa_msgs[0].recipient_phone == "+15125550177"

        tasks = db.execute(select(FollowUpTask)).scalars().all()
        assert len(tasks) == 1
        assert tasks[0].platform == "linkedin"
        assert tasks[0].target_url == "https://linkedin.com/company/acme-dental"

        # Verify FastAPI extension endpoints (messaging keys, tasks CRUD, Meta WA STOP webhook)
        app.dependency_overrides[get_app_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: user
        client = TestClient(app)

        import hashlib
        import hmac
        import json

        r_put = client.put(
            "/api/marketing/messaging-keys",
            json={
                "metaWhatsappVerifyToken": "vtok123",
                "metaWhatsappAppSecret": "app_sec_test",
                "airtableApiKey": "pat_secret_12345",
            },
        )
        assert r_put.status_code == 200
        assert r_put.json()["keys"]["airtableApiKey"]["configured"] is True

        r_verify = client.get(
            "/api/marketing/webhooks/whatsapp/meta"
            "?hub.mode=subscribe&hub.verify_token=vtok123&hub.challenge=CHAL99"
        )
        assert r_verify.status_code == 200
        assert r_verify.text == "CHAL99"

        stop_payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"display_phone_number": "15550001111"},
                                "messages": [
                                    {
                                        "id": "wamid.in.1",
                                        "from": "15125550177",
                                        "type": "text",
                                        "text": {"body": "STOP"},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }
        stop_body = json.dumps(stop_payload).encode("utf-8")
        stop_sig = (
            "sha256="
            + hmac.new(b"app_sec_test", stop_body, hashlib.sha256).hexdigest()
        )
        r_stop = client.post(
            "/api/marketing/webhooks/whatsapp/meta",
            content=stop_body,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": stop_sig,
            },
        )
        assert r_stop.status_code == 200
        assert r_stop.json()["matched"] == 1
        db.refresh(lead)
        assert lead.suppressed is True

        r_tasks = client.get("/api/marketing/tasks?status=open")
        assert r_tasks.status_code == 200
        assert r_tasks.json()["total"] == 1

        tid = r_tasks.json()["items"][0]["id"]
        r_done = client.patch(f"/api/marketing/tasks/{tid}", json={"status": "done"})
        assert r_done.status_code == 200
        assert r_done.json()["status"] == "done"
    finally:
        app.dependency_overrides.clear()
        db.close()
