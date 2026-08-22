"""Tests for CRM clients (real HTTP contract via httpx.MockTransport + no mock bypass)."""

from unittest.mock import patch

import httpx
import pytest

from app.export.crm import (
    CRMSyncError,
    GoHighLevelClient,
    HubSpotClient,
    PipedriveClient,
    _split_person_name,
    get_crm_client,
)


def test_crm_rejects_empty_token():
    with pytest.raises(CRMSyncError):
        HubSpotClient(access_token="")
    with pytest.raises(CRMSyncError):
        GoHighLevelClient(access_token="   ")


def test_hubspot_creates_and_deduplicates_via_real_http():
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(("POST", url, json))
        req = httpx.Request("POST", url)
        if url.endswith("/search"):
            return httpx.Response(200, json={"results": []}, request=req)
        return httpx.Response(201, json={"id": "hs-42"}, request=req)

    def fake_patch(url, headers=None, json=None, timeout=None):
        calls.append(("PATCH", url, json))
        return httpx.Response(200, json={"id": "hs-99"}, request=httpx.Request("PATCH", url))

    client = HubSpotClient(access_token="test-real-looking-token")
    with patch("app.export.crm.httpx.post", side_effect=fake_post):
        res = client.sync_contact({"name": "Jane Doe", "email": "jane@example.com"})
    assert res["status"] == "created"
    assert res["crm_id"] == "hs-42"
    assert res["deduplicated"] is False

    def fake_search_hit(url, headers=None, json=None, timeout=None):
        return httpx.Response(
            200,
            json={"results": [{"id": "hs-99"}]},
            request=httpx.Request("POST", url),
        )

    with (
        patch("app.export.crm.httpx.post", side_effect=fake_search_hit),
        patch("app.export.crm.httpx.patch", side_effect=fake_patch),
    ):
        dup = client.sync_contact({"name": "Jane Doe", "email": "jane@example.com"})
    assert dup["status"] == "updated"
    assert dup["crm_id"] == "hs-99"
    assert dup["deduplicated"] is True


def test_gohighlevel_uses_real_http_even_if_token_contains_test():
    def fake_post(url, headers=None, json=None, timeout=None):
        assert url == "https://services.leadconnectorhq.com/contacts/upsert"
        return httpx.Response(
            200,
            json={"contact": {"id": "ghl-7"}},
            request=httpx.Request("POST", url),
        )

    client = GoHighLevelClient(access_token="tok_test_abc")
    with patch("app.export.crm.httpx.post", side_effect=fake_post):
        res = client.sync_contact({"name": "Bob Smith", "email": "bob@example.com"})
    assert res["crm_id"] == "ghl-7"


def test_pipedrive_creates_person_via_real_http():
    def fake_get(url, headers=None, params=None, timeout=None):
        return httpx.Response(200, json={"data": {"items": []}}, request=httpx.Request("GET", url))

    def fake_post(url, headers=None, json=None, timeout=None):
        return httpx.Response(201, json={"data": {"id": 123}}, request=httpx.Request("POST", url))

    client = PipedriveClient(access_token="pd_live_test_token")
    with (
        patch("app.export.crm.httpx.get", side_effect=fake_get),
        patch("app.export.crm.httpx.post", side_effect=fake_post),
    ):
        res = client.sync_contact({"name": "Alice", "email": "alice@example.com"})
    assert res["crm_id"] == "123"
    assert res["status"] == "created"


def test_crm_factory():
    assert isinstance(get_crm_client("hubspot", "token"), HubSpotClient)
    assert isinstance(get_crm_client("gohighlevel", "token"), GoHighLevelClient)
    assert isinstance(get_crm_client("pipedrive", "token"), PipedriveClient)
    with pytest.raises(ValueError):
        get_crm_client("unsupported_crm", "token")


def test_split_person_name_strips_trailing_title():
    assert _split_person_name("Sarah Jenkins, Owner") == ("Sarah Jenkins", "Sarah", "Jenkins")
    assert _split_person_name("  Alice  ") == ("Alice", "Alice", "")
    assert _split_person_name("") == ("", "", "")


def test_crm_extracts_first_csv_value_and_strips_title():
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        req = httpx.Request("POST", url)
        if url.endswith("/search"):
            return httpx.Response(200, json={"results": []}, request=req)
        captured["props"] = json["properties"]
        return httpx.Response(201, json={"id": "hs-100"}, request=req)

    client = HubSpotClient(access_token="tok_abc")
    with patch("app.export.crm.httpx.post", side_effect=fake_post):
        res = client.sync_contact(
            {
                "name": "Sarah Jenkins, Owner",
                "email": "sarah@acme.com, info@acme.com",
                "phone": "+15551112222, +15553334444",
                "website": "https://acme.com, https://old.acme.com",
                "company": "Acme Corp",
            }
        )
    assert res["status"] == "created"
    assert captured["props"]["firstname"] == "Sarah"
    assert captured["props"]["lastname"] == "Jenkins"
    assert captured["props"]["email"] == "sarah@acme.com"
    assert captured["props"]["phone"] == "+15551112222"
    assert captured["props"]["website"] == "https://acme.com"


def test_crm_rejects_empty_contact():
    for cls in (HubSpotClient, GoHighLevelClient, PipedriveClient):
        client = cls(access_token="tok_abc")
        with pytest.raises(CRMSyncError):
            client.sync_contact({"email": "  ", "phone": None, "name": "", "company": ""})


def test_gohighlevel_includes_location_id_and_omits_none_keys():
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["payload"] = json
        return httpx.Response(
            200,
            json={"contact": {"id": "ghl-55"}},
            request=httpx.Request("POST", url),
        )

    client = GoHighLevelClient(access_token="tok_abc", location_id="loc_999")
    with patch("app.export.crm.httpx.post", side_effect=fake_post):
        res = client.sync_contact({"name": "Bob Smith, CEO", "email": "bob@example.com"})
    assert res["crm_id"] == "ghl-55"
    assert captured["payload"]["locationId"] == "loc_999"
    assert captured["payload"]["firstName"] == "Bob"
    assert captured["payload"]["lastName"] == "Smith"
    assert all(v is not None for v in captured["payload"].values())
    assert "phone" not in captured["payload"]


def test_pipedrive_handles_null_data_in_search():
    def fake_get(url, headers=None, params=None, timeout=None):
        return httpx.Response(200, json={"data": None}, request=httpx.Request("GET", url))

    def fake_post(url, headers=None, json=None, timeout=None):
        return httpx.Response(201, json={"data": {"id": 456}}, request=httpx.Request("POST", url))

    client = PipedriveClient(access_token="pd_tok")
    with (
        patch("app.export.crm.httpx.get", side_effect=fake_get),
        patch("app.export.crm.httpx.post", side_effect=fake_post),
    ):
        res = client.sync_contact({"name": "Carol", "email": "carol@example.com"})
    assert res["crm_id"] == "456"
    assert res["status"] == "created"


def test_hubspot_and_pipedrive_surface_auth_and_rate_limit_errors_on_search():
    def fake_hs_429(url, headers=None, json=None, timeout=None):
        return httpx.Response(429, text="rate limit", request=httpx.Request("POST", url))

    hs = HubSpotClient(access_token="hs_tok")
    with patch("app.export.crm.httpx.post", side_effect=fake_hs_429):
        with pytest.raises(CRMSyncError, match="429"):
            hs.sync_contact({"name": "Jane", "email": "jane@example.com"})

    def fake_pd_401(url, headers=None, params=None, timeout=None):
        return httpx.Response(401, text="invalid token", request=httpx.Request("GET", url))

    pd = PipedriveClient(access_token="pd_tok")
    with patch("app.export.crm.httpx.get", side_effect=fake_pd_401):
        with pytest.raises(CRMSyncError, match="401"):
            pd.sync_contact({"name": "Jane", "email": "jane@example.com"})


def test_push_crm_runner_skip_resync_ghl_normalization_and_last_event():
    from types import SimpleNamespace

    from app.db.models.integration import IntegrationConnection
    from app.marketing.enrichment.runner import execute_enrichment_node

    class _FakeScalarResult:
        def __init__(self, obj):
            self._obj = obj

        def scalar_one_or_none(self):
            return self._obj

    class _FakeDB:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, stmt):
            return _FakeScalarResult(self._conn)

    conn = IntegrationConnection(
        provider="gohighlevel",
        config={"access_token": "tok_live", "locationId": "loc_123"},
    )
    db = _FakeDB(conn)
    automation = SimpleNamespace(owner_id=None, lead_set_id=None)

    lead_already = SimpleNamespace(
        email="a@acme.com",
        phone=None,
        mobile_phone=None,
        decision_maker="Jane Doe, Founder",
        name="Acme",
        website="https://acme.com",
        tags="warm, crm-gohighlevel",
    )
    status, msg, _ = execute_enrichment_node(
        db,
        automation=automation,
        result=lead_already,
        node_type="push_crm",
        data={"provider": "ghl"},
    )
    assert status == "skipped"
    assert "already synced" in msg.lower()

    captured = {}

    class _FakeCRM:
        def sync_contact(self, payload):
            captured["payload"] = payload
            return {"status": "created", "crm_id": "ghl-1"}

    def _fake_factory(provider, token, *, location_id=None):
        captured["provider"] = provider
        captured["location_id"] = location_id
        return _FakeCRM()

    with patch("app.marketing.enrichment.runner.get_crm_client", side_effect=_fake_factory):
        status2, msg2, _ = execute_enrichment_node(
            db,
            automation=automation,
            result=lead_already,
            node_type="push_crm",
            data={"provider": "ghl", "skipIfAlreadySynced": False},
        )
    assert status2 == "enriched"
    assert "gohighlevel" in msg2
    assert captured["provider"] == "gohighlevel"
    assert captured["location_id"] == "loc_123"
    assert conn.last_event_at is not None
    assert "Acme" in (conn.last_event_summary or "")


def test_push_crm_graph_validation():
    from app.marketing.graph import validate_graph

    def _graph(provider):
        return {
            "nodes": [
                {"id": "s1", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {
                    "id": "p1",
                    "type": "push_crm",
                    "position": {"x": 0, "y": 100},
                    "data": {"provider": provider},
                },
            ],
            "edges": [{"id": "e1", "source": "s1", "target": "p1"}],
        }

    for valid in ("hubspot", "gohighlevel", "ghl", "pipedrive"):
        res = validate_graph(_graph(valid), {})
        assert res["errors"] == [], f"Unexpected errors for {valid}: {res['errors']}"

    bad = validate_graph(_graph("salesforce"), {})
    assert any("Unsupported CRM provider" in e["message"] for e in bad["errors"])
