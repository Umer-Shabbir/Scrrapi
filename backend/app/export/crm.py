"""CRM Sync and Deduplication Module.

Handles direct contact sync to HubSpot, GoHighLevel (GHL), and Pipedrive with
automatic deduplication against existing CRM contacts.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

VALID_CRM_PROVIDERS = ("hubspot", "gohighlevel", "ghl", "pipedrive")


class CRMSyncError(Exception):
    pass


def _split_person_name(raw_name: str | None) -> tuple[str, str, str]:
    """Return `(full_name, first_name, last_name)` stripping trailing `, Title` suffixes."""
    cleaned = (raw_name or "").strip()
    if "," in cleaned:
        cleaned = cleaned.split(",", 1)[0].strip()
    if not cleaned:
        return "", "", ""
    parts = cleaned.split(" ", 1)
    first = parts[0].strip()
    last = parts[1].strip() if len(parts) > 1 else ""
    return cleaned, first, last


def _first_contact_value(raw: str | None) -> str | None:
    if not raw:
        return None
    first = str(raw).split(",")[0].strip()
    return first or None


def _http_err_detail(provider_label: str, exc: httpx.HTTPError) -> str:
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        code = exc.response.status_code
        body = (exc.response.text or "")[:200].replace("\n", " ").strip()
        if code == 429:
            return f"{provider_label} rate limited (HTTP 429)"
        if code in {401, 403}:
            return f"{provider_label} auth error (HTTP {code}): {body or 'check token/scopes'}"
        return f"{provider_label} HTTP {code}: {body or exc}"
    return f"{provider_label} sync failed: {exc}"


class BaseCRMClient:
    def __init__(self, access_token: str, *, location_id: str | None = None):
        if not access_token or not access_token.strip():
            raise CRMSyncError("CRM access token is missing")
        self.access_token = access_token.strip()
        self.location_id = (location_id or "").strip() or None

    def sync_contact(self, contact_data: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class HubSpotClient(BaseCRMClient):
    """Syncs contacts with HubSpot CRM via HubSpot Contacts v3 API."""

    def sync_contact(self, contact_data: dict[str, Any]) -> dict[str, Any]:
        email = _first_contact_value(contact_data.get("email"))
        phone = _first_contact_value(contact_data.get("phone"))
        website = _first_contact_value(contact_data.get("website"))
        company = str(contact_data.get("company") or "").strip()
        full_name, firstname, lastname = _split_person_name(contact_data.get("name"))

        if not any((email, phone, company, full_name)):
            raise CRMSyncError("Contact has no email, phone, company, or name to sync")

        properties: dict[str, str] = {}
        if firstname:
            properties["firstname"] = firstname
        if lastname:
            properties["lastname"] = lastname
        if phone:
            properties["phone"] = phone
        if website:
            properties["website"] = website
        if company or full_name:
            properties["company"] = company or full_name
        if email:
            properties["email"] = email

        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

        try:
            existing_id = None
            if email:
                search_res = httpx.post(
                    "https://api.hubapi.com/crm/v3/objects/contacts/search",
                    headers=headers,
                    json={
                        "filterGroups": [
                            {
                                "filters": [
                                    {
                                        "propertyName": "email",
                                        "operator": "EQ",
                                        "value": email,
                                    }
                                ]
                            }
                        ]
                    },
                    timeout=10.0,
                )
                if search_res.status_code in {401, 403, 429}:
                    search_res.raise_for_status()
                if search_res.status_code == 200:
                    payload = search_res.json() or {}
                    results = payload.get("results") or []
                    if results:
                        existing_id = results[0].get("id")

            if existing_id:
                patch_res = httpx.patch(
                    f"https://api.hubapi.com/crm/v3/objects/contacts/{existing_id}",
                    headers=headers,
                    json={"properties": properties},
                    timeout=10.0,
                )
                patch_res.raise_for_status()
                return {
                    "provider": "hubspot",
                    "status": "updated",
                    "crm_id": existing_id,
                    "deduplicated": True,
                    "message": "Contact updated in HubSpot (deduplicated by email)",
                }

            create_res = httpx.post(
                "https://api.hubapi.com/crm/v3/objects/contacts",
                headers=headers,
                json={"properties": properties},
                timeout=10.0,
            )
            create_res.raise_for_status()
            data = create_res.json() or {}
            return {
                "provider": "hubspot",
                "status": "created",
                "crm_id": data.get("id"),
                "deduplicated": False,
                "message": "New contact created in HubSpot",
            }
        except httpx.HTTPError as exc:
            logger.error("HubSpot sync failed: %s", exc)
            raise CRMSyncError(_http_err_detail("HubSpot", exc)) from exc


class GoHighLevelClient(BaseCRMClient):
    """Syncs contacts with GoHighLevel (GHL) CRM via GHL API v2."""

    def sync_contact(self, contact_data: dict[str, Any]) -> dict[str, Any]:
        email = _first_contact_value(contact_data.get("email"))
        phone = _first_contact_value(contact_data.get("phone"))
        website = _first_contact_value(contact_data.get("website"))
        company = str(contact_data.get("company") or "").strip()
        full_name, firstname, lastname = _split_person_name(contact_data.get("name"))

        if not any((email, phone, company, full_name)):
            raise CRMSyncError("Contact has no email, phone, company, or name to sync")

        payload: dict[str, Any] = {}
        if firstname:
            payload["firstName"] = firstname
        if lastname:
            payload["lastName"] = lastname
        if full_name:
            payload["name"] = full_name
        if email:
            payload["email"] = email
        if phone:
            payload["phone"] = phone
        if website:
            payload["website"] = website
        if company or full_name:
            payload["companyName"] = company or full_name
        loc = str(contact_data.get("locationId") or self.location_id or "").strip()
        if loc:
            payload["locationId"] = loc

        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Version": "2021-07-28",
            "Content-Type": "application/json",
        }

        try:
            res = httpx.post(
                "https://services.leadconnectorhq.com/contacts/upsert",
                headers=headers,
                json=payload,
                timeout=10.0,
            )
            res.raise_for_status()
            data = res.json() or {}
            contact_obj = data.get("contact") or {}
            return {
                "provider": "gohighlevel",
                "status": "upserted",
                "crm_id": contact_obj.get("id"),
                "deduplicated": True,
                "message": "Contact synced to GoHighLevel (auto-deduplicated)",
            }
        except httpx.HTTPError as exc:
            logger.error("GoHighLevel sync failed: %s", exc)
            raise CRMSyncError(_http_err_detail("GoHighLevel", exc)) from exc


class PipedriveClient(BaseCRMClient):
    """Syncs persons/organizations with Pipedrive CRM via Pipedrive REST API v1."""

    def sync_contact(self, contact_data: dict[str, Any]) -> dict[str, Any]:
        email = _first_contact_value(contact_data.get("email"))
        phone = _first_contact_value(contact_data.get("phone"))
        company = str(contact_data.get("company") or "").strip()
        full_name, _first, _last = _split_person_name(contact_data.get("name"))
        display_name = full_name or company or email

        if not any((email, phone, company, full_name)):
            raise CRMSyncError("Contact has no email, phone, company, or name to sync")

        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

        try:
            existing_id = None
            if email:
                search_res = httpx.get(
                    "https://api.pipedrive.com/v1/persons/search",
                    headers=headers,
                    params={"term": email, "fields": "email"},
                    timeout=10.0,
                )
                if search_res.status_code in {401, 403, 429}:
                    search_res.raise_for_status()
                if search_res.status_code == 200:
                    payload = search_res.json() or {}
                    data_obj = payload.get("data") or {}
                    items = data_obj.get("items") or []
                    if items:
                        existing_id = (items[0].get("item") or {}).get("id")

            if existing_id:
                update_payload: dict[str, Any] = {"name": display_name or "Unknown"}
                if phone:
                    update_payload["phone"] = [{"value": phone, "primary": True}]
                res = httpx.put(
                    f"https://api.pipedrive.com/v1/persons/{existing_id}",
                    headers=headers,
                    json=update_payload,
                    timeout=10.0,
                )
                res.raise_for_status()
                return {
                    "provider": "pipedrive",
                    "status": "updated",
                    "crm_id": str(existing_id),
                    "deduplicated": True,
                    "message": "Pipedrive person updated (deduplicated by email)",
                }

            create_payload: dict[str, Any] = {"name": display_name or "Unknown"}
            if email:
                create_payload["email"] = [{"value": email, "primary": True}]
            if phone:
                create_payload["phone"] = [{"value": phone, "primary": True}]

            res = httpx.post(
                "https://api.pipedrive.com/v1/persons",
                headers=headers,
                json=create_payload,
                timeout=10.0,
            )
            res.raise_for_status()
            data = (res.json() or {}).get("data") or {}
            return {
                "provider": "pipedrive",
                "status": "created",
                "crm_id": str(data.get("id")),
                "deduplicated": False,
                "message": "New person created in Pipedrive",
            }
        except httpx.HTTPError as exc:
            logger.error("Pipedrive sync failed: %s", exc)
            raise CRMSyncError(_http_err_detail("Pipedrive", exc)) from exc


def get_crm_client(
    provider: str, access_token: str, *, location_id: str | None = None
) -> BaseCRMClient:
    prov = (provider or "").strip().lower()
    if prov == "hubspot":
        return HubSpotClient(access_token)
    if prov in ("gohighlevel", "ghl"):
        return GoHighLevelClient(access_token, location_id=location_id)
    if prov == "pipedrive":
        return PipedriveClient(access_token)
    raise ValueError(f"Unsupported CRM provider: {provider}")
