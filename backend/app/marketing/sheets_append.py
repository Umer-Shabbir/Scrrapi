"""Google Sheets & Airtable Append/Upsert Row helpers for `sheets_append` automation nodes."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models.result import Result
from app.marketing.messaging_keys import get_messaging_key
from app.marketing.tokens import build_lead_context, render_template
from app.scraping.common.lead_score import lead_score

DEFAULT_COLUMNS: list[tuple[str, str]] = [
    ("name", "{{name}}"),
    ("category", "{{category}}"),
    ("email", "{{email}}"),
    ("phone", "{{phone}}"),
    ("mobile_phone", "{{mobile_phone}}"),
    ("website", "{{website}}"),
    ("decision_maker", "{{decision_maker}}"),
    ("city", "{{city}}"),
    ("state", "{{state}}"),
    ("rating", "{{rating}}"),
    ("reviews_count", "{{reviews_count}}"),
    ("score", "{{score}}"),
    ("tags", "{{tags}}"),
    ("place_key", "{{place_key}}"),
]

_SHEET_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_SHEETS_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def extract_spreadsheet_id(raw: str | None) -> str | None:
    text = str(raw or "").strip()
    if not text:
        return None
    m = _SHEET_ID_RE.search(text)
    if m:
        return m.group(1)
    if re.fullmatch(r"[a-zA-Z0-9-_]{15,}", text):
        return text
    return None


def parse_column_mapping(raw_mapping: Any) -> list[tuple[str, str]]:
    """Accept list of `{header, value}` dicts, dict `{header: template}`, or fallback defaults."""
    if isinstance(raw_mapping, list) and raw_mapping:
        out: list[tuple[str, str]] = []
        for item in raw_mapping:
            if not isinstance(item, dict):
                continue
            header = str(item.get("header") or "").strip()
            val = str(item.get("value") or "")
            if header:
                out.append((header, val))
        if out:
            return out
    if isinstance(raw_mapping, dict) and raw_mapping:
        out = [(str(k).strip(), str(v)) for k, v in raw_mapping.items() if str(k).strip()]
        if out:
            return out
    return list(DEFAULT_COLUMNS)


def build_row_pairs(
    result: Result,
    raw_mapping: Any,
    *,
    score_weights: dict[str, int] | None = None,
) -> tuple[list[str], list[str]]:
    """Render `(headers, values)` for a lead Result."""
    mapping = parse_column_mapping(raw_mapping)
    ctx = build_lead_context(result)
    score_info = lead_score(result, score_weights)
    ctx["score"] = str(score_info["value"])
    ctx["score_reasons"] = "; ".join(score_info["reasons"])
    ctx["place_key"] = str(getattr(result, "place_key", None) or "")
    reviews_val = getattr(result, "reviews_count", None)
    rating_val = getattr(result, "rating", None)
    ctx["reviews_count"] = str(reviews_val) if reviews_val is not None else ""
    ctx["rating"] = str(rating_val) if rating_val is not None else ""
    ctx["tags"] = str(getattr(result, "tags", None) or "")
    ctx["is_unclaimed"] = str(bool(getattr(result, "is_unclaimed", False)))

    headers: list[str] = []
    values: list[str] = []
    for header, template in mapping:
        headers.append(header)
        rendered = render_template(template, ctx, resolve_spintax=False).strip()
        values.append(rendered)
    return headers, values


def _load_google_credentials(db: Session):
    from google.oauth2 import service_account

    raw_json = get_messaging_key(db, "googleSheetsCredentialsJson")
    if raw_json:
        info = json.loads(raw_json)
        return service_account.Credentials.from_service_account_info(info, scopes=_SHEETS_SCOPES)
    path = (get_settings().google_sheets_credentials_path or "").strip()
    if path:
        return service_account.Credentials.from_service_account_file(path, scopes=_SHEETS_SCOPES)
    return None


def _col_letter(idx_zero_based: int) -> str:
    n = idx_zero_based + 1
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _format_airtable_error(resp: httpx.Response, prefix: str = "Airtable") -> str:
    detail = ""
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict) and err.get("message"):
            detail = str(err["message"])[:220]
        elif isinstance(err, str) and err.strip():
            detail = err.strip()[:220]
    if not detail:
        detail = (resp.text or "").replace("\n", " ").strip()[:220]
    if resp.status_code == 429:
        return f"{prefix} rate limited (HTTP 429): {detail}"
    if resp.status_code in {401, 403}:
        return f"{prefix} auth error (HTTP {resp.status_code}): {detail}"
    return f"{prefix} HTTP {resp.status_code}: {detail}"


def _escape_airtable_formula_value(value: str) -> str:
    cleaned = value.replace("\r", " ").replace("\n", " ")
    return cleaned.replace("\\", "\\\\").replace("'", "\\'")


def _quote_sheet_tab(tab_name: str) -> str:
    tab = (tab_name or "Sheet1").strip() or "Sheet1"
    if any(ch in tab for ch in " '!"):
        return f"'{tab.replace(chr(39), chr(39) * 2)}'"
    return tab


def append_to_google_sheet(
    db: Session,
    *,
    spreadsheet_id_or_url: str,
    sheet_tab: str,
    headers: list[str],
    values: list[str],
    dedupe_by_field: str = "none",
    update_on_duplicate: bool = False,
    create_headers_if_empty: bool = True,
) -> dict[str, Any]:
    from googleapiclient.discovery import build

    sheet_id = extract_spreadsheet_id(spreadsheet_id_or_url)
    if not sheet_id:
        return {"ok": False, "skipped": False, "error": "Invalid Google Spreadsheet ID or URL"}

    creds = _load_google_credentials(db)
    if creds is None:
        return {
            "ok": False,
            "skipped": True,
            "error": (
                "Google Sheets Service Account credentials not configured. "
                "Add Service Account JSON in Automations → Settings or set "
                "GOOGLE_SHEETS_CREDENTIALS_PATH."
            ),
        }

    quoted_tab = _quote_sheet_tab(sheet_tab)
    sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)

    # Read existing values to check header & optional dedupe
    existing = (
        sheets.spreadsheets()
        .values()
        .get(spreadsheetId=sheet_id, range=f"{quoted_tab}!A1:ZZ")
        .execute()
        .get("values", [])
    )

    if not existing and create_headers_if_empty:
        sheets.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=f"{quoted_tab}!A1",
            valueInputOption="RAW",
            body={"values": [headers]},
        ).execute()
        existing = [headers]

    header_row = existing[0] if existing else headers
    headers_lower = [h.strip().lower() for h in headers]
    header_row_lower = [str(h).strip().lower() for h in header_row]
    dedupe_key = (dedupe_by_field or "none").strip().lower()
    if dedupe_key != "none" and dedupe_key in headers_lower:
        target_val = values[headers_lower.index(dedupe_key)].strip().lower()
        if target_val and dedupe_key in header_row_lower:
            col_idx = header_row_lower.index(dedupe_key)
            for row_offset, existing_row in enumerate(existing[1:], start=2):
                cell = (
                    str(existing_row[col_idx]).strip().lower()
                    if col_idx < len(existing_row)
                    else ""
                )
                if cell == target_val:
                    if update_on_duplicate:
                        end_col = _col_letter(max(0, len(values) - 1))
                        sheets.spreadsheets().values().update(
                            spreadsheetId=sheet_id,
                            range=f"{quoted_tab}!A{row_offset}:{end_col}{row_offset}",
                            valueInputOption="RAW",
                            body={"values": [values]},
                        ).execute()
                        return {"ok": True, "action": "updated", "row": row_offset}
                    return {"ok": True, "action": "skipped_duplicate", "row": row_offset}

    # Use RAW so phone numbers (+1...) are preserved verbatim and formulas cannot execute.
    sheets.spreadsheets().values().append(
        spreadsheetId=sheet_id,
        range=f"{quoted_tab}!A1",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": [values]},
    ).execute()
    return {"ok": True, "action": "appended", "row": len(existing) + 1}


def append_to_airtable(
    db: Session,
    *,
    base_id: str,
    table_name: str,
    headers: list[str],
    values: list[str],
    dedupe_by_field: str = "none",
    update_on_duplicate: bool = False,
    timeout: float = 15.0,
) -> dict[str, Any]:
    api_key = get_messaging_key(db, "airtableApiKey")
    if not api_key:
        return {
            "ok": False,
            "skipped": True,
            "error": (
                "Airtable Personal Access Token not configured. "
                "Add Airtable API Key in Automations → Settings."
            ),
        }

    base = (base_id or "").strip()
    table = (table_name or "").strip()
    if not base or not table:
        return {
            "ok": False,
            "skipped": False,
            "error": "Airtable Base ID and Table Name are required",
        }

    url = f"https://api.airtable.com/v0/{quote(base, safe='')}/{quote(table, safe='')}"
    auth_headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    fields = {h: v for h, v in zip(headers, values, strict=False) if h}
    fields_by_lower = {k.strip().lower(): k for k in fields}

    dedupe_key_low = (dedupe_by_field or "none").strip().lower()
    if dedupe_key_low != "none" and dedupe_key_low in fields_by_lower:
        actual_key = fields_by_lower[dedupe_key_low]
        raw_val = str(fields[actual_key] or "").strip()
        if raw_val:
            escaped = _escape_airtable_formula_value(raw_val)
            formula = f"{{{actual_key}}}='{escaped}'"
            search_resp = httpx.get(
                url,
                headers=auth_headers,
                params={"filterByFormula": formula, "maxRecords": 1},
                timeout=timeout,
            )
            if search_resp.status_code >= 400:
                return {
                    "ok": False,
                    "skipped": False,
                    "error": _format_airtable_error(search_resp, "Airtable search"),
                }
            try:
                search_json = search_resp.json() if search_resp.content else {}
            except ValueError:
                search_json = {}
            records = (search_json or {}).get("records") or []
            if records:
                rec_id = records[0].get("id")
                if update_on_duplicate and rec_id:
                    patch_resp = httpx.patch(
                        f"{url}/{quote(str(rec_id), safe='')}",
                        headers=auth_headers,
                        json={"fields": fields},
                        timeout=timeout,
                    )
                    if patch_resp.status_code >= 400:
                        return {
                            "ok": False,
                            "skipped": False,
                            "error": _format_airtable_error(patch_resp, "Airtable PATCH"),
                        }
                    return {"ok": True, "action": "updated", "recordId": rec_id}
                return {"ok": True, "action": "skipped_duplicate", "recordId": rec_id}

    post_resp = httpx.post(url, headers=auth_headers, json={"fields": fields}, timeout=timeout)
    if post_resp.status_code >= 400:
        return {
            "ok": False,
            "skipped": False,
            "error": _format_airtable_error(post_resp),
        }
    try:
        rec = post_resp.json() if post_resp.content else {}
    except ValueError:
        rec = {}
    return {
        "ok": True,
        "action": "appended",
        "recordId": rec.get("id") if isinstance(rec, dict) else None,
    }


def execute_sheets_append_node(
    db: Session,
    *,
    result: Result,
    data: dict[str, Any],
    score_weights: dict[str, int] | None = None,
) -> dict[str, Any]:
    provider = str(data.get("provider") or "google_sheets").strip().lower()
    headers, values = build_row_pairs(
        result, data.get("columnMapping"), score_weights=score_weights
    )
    dedupe_by = str(data.get("dedupeByField") or "none").strip()
    update_on_dup = bool(data.get("updateOnDuplicate", False))
    create_headers = data.get("createHeadersIfEmpty") is not False

    try:
        if provider == "airtable":
            res = append_to_airtable(
                db,
                base_id=str(data.get("airtableBaseId") or ""),
                table_name=str(data.get("airtableTableName") or ""),
                headers=headers,
                values=values,
                dedupe_by_field=dedupe_by,
                update_on_duplicate=update_on_dup,
            )
            label = "Airtable"
        else:
            res = append_to_google_sheet(
                db,
                spreadsheet_id_or_url=str(data.get("spreadsheetId") or ""),
                sheet_tab=str(data.get("sheetTab") or "Sheet1"),
                headers=headers,
                values=values,
                dedupe_by_field=dedupe_by,
                update_on_duplicate=update_on_dup,
                create_headers_if_empty=create_headers,
            )
            label = "Google Sheets"
    except Exception as exc:  # noqa: BLE001 -- surface clean node failure without crashing tick
        return {
            "outcome": "failed",
            "summary": f"{provider} error: {exc}",
            "details": {"provider": provider, "error": str(exc)},
        }

    if not res.get("ok"):
        return {
            "outcome": "skipped" if res.get("skipped") else "failed",
            "summary": f"{label}: {res.get('error')}",
            "details": {"provider": provider, "error": res.get("error")},
        }

    action = res.get("action") or "appended"
    return {
        "outcome": "skipped" if action == "skipped_duplicate" else "enriched",
        "summary": f"{label}: {action.replace('_', ' ')} ({len(values)} cols)",
        "details": {"provider": provider, **res},
    }
