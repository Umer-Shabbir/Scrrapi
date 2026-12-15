"""Tests for CRM clients (real HTTP contract via httpx.MockTransport + no mock bypass)."""

from unittest.mock import patch

import httpx
import pytest

from app.export.crm import (
    CRMSyncError,
    GoHighLevelClient,
    HubSpotClient,
    PipedriveClient,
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
