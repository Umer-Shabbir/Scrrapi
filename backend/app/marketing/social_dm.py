"""Social DM / Manual Follow-Up Task execution helpers (Unipile, HeyReach, Task Queue)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.db.models.marketing import Automation, FollowUpTask
from app.db.models.result import Result
from app.marketing.messaging_keys import get_messaging_key
from app.marketing.time_utils import utc_now

SOCIAL_PLATFORM_PRIORITY = ("linkedin", "instagram", "facebook", "twitter")
_JUNK_PROFILE_VALUES = {"n/a", "na", "none", "null", "-", "unknown"}


def _first_url(raw: str | None) -> str | None:
    if not raw:
        return None
    for part in str(raw).split(","):
        cleaned = part.strip()
        if not cleaned or cleaned.lower() in _JUNK_PROFILE_VALUES:
            continue
        low = cleaned.lower()
        if low.startswith(("javascript:", "mailto:", "tel:", "data:")):
            continue
        if not low.startswith(("http://", "https://")):
            if "." not in cleaned or " " in cleaned:
                continue
            cleaned = f"https://{cleaned}"
        return cleaned
    return None


def _split_dm_name(raw_name: str | None) -> tuple[str, str]:
    cleaned = (raw_name or "").strip()
    if "," in cleaned:
        cleaned = cleaned.split(",", 1)[0].strip()
    if not cleaned:
        return "", ""
    parts = cleaned.split(" ", 1)
    return parts[0].strip(), (parts[1].strip() if len(parts) > 1 else "")


def _format_dm_error(resp: httpx.Response, label: str) -> str:
    detail = ""
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        for key in ("message", "detail", "title"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                detail = val.strip()[:220]
                break
        if not detail and isinstance(payload.get("error"), dict):
            msg = payload["error"].get("message")
            if isinstance(msg, str) and msg.strip():
                detail = msg.strip()[:220]
    if not detail:
        detail = (resp.text or "").replace("\n", " ").strip()[:220]
    if resp.status_code == 429:
        return f"{label} rate limited (HTTP 429): {detail}"
    if resp.status_code in {401, 403}:
        return f"{label} auth error (HTTP {resp.status_code}): {detail}"
    return f"{label} HTTP {resp.status_code}: {detail}"


def resolve_social_target(result: Result, platform: str = "auto") -> tuple[str | None, str | None]:
    """Return `(platform_name, profile_url)` from a lead Result."""
    req = (platform or "auto").strip().lower()
    if req in SOCIAL_PLATFORM_PRIORITY:
        url = _first_url(getattr(result, req, None))
        return (req, url) if url else (req, None)

    for plat in SOCIAL_PLATFORM_PRIORITY:
        url = _first_url(getattr(result, plat, None))
        if url:
            return plat, url
    return None, None


def send_unipile_dm(
    *,
    api_key: str,
    dsn: str,
    account_id: str,
    target_url: str,
    platform: str,
    message_text: str,
    timeout: float = 15.0,
) -> dict[str, Any]:
    from app.marketing.webhook import validate_webhook_url

    if not api_key.strip() or not dsn.strip() or not account_id.strip():
        return {
            "ok": False,
            "provider": "unipile",
            "error": "Unipile API key, DSN, or account ID is missing",
        }
    body_clean = (message_text or "").strip()
    if not body_clean:
        return {"ok": False, "provider": "unipile", "error": "Social DM message cannot be empty"}
    if not target_url.strip():
        return {"ok": False, "provider": "unipile", "error": "Target profile URL is missing"}

    base = dsn.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = f"https://{base}"
    safe_base, url_err = validate_webhook_url(base, resolve_dns=False)
    if url_err or not safe_base:
        return {
            "ok": False,
            "provider": "unipile",
            "error": f"Invalid Unipile DSN: {url_err or 'invalid URL'}",
        }
    url = f"{safe_base}/api/v1/chats"
    headers = {
        "X-API-KEY": api_key.strip(),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload = {
        "account_id": account_id.strip(),
        "text": body_clean[:2000],
        "attendees_ids": [target_url.strip()],
        "platform": platform.upper(),
    }
    resp = httpx.post(url, headers=headers, json=payload, timeout=timeout)
    if resp.status_code >= 400:
        return {
            "ok": False,
            "provider": "unipile",
            "error": _format_dm_error(resp, "Unipile"),
        }
    return {"ok": True, "provider": "unipile", "error": None}


def send_heyreach_dm(
    *,
    api_key: str,
    campaign_id: str,
    target_url: str,
    result: Result,
    message_text: str,
    timeout: float = 15.0,
) -> dict[str, Any]:
    if not api_key.strip() or not str(campaign_id or "").strip():
        return {
            "ok": False,
            "provider": "heyreach",
            "error": "HeyReach API key or campaign ID is missing",
        }
    body_clean = (message_text or "").strip()
    if not body_clean:
        return {"ok": False, "provider": "heyreach", "error": "Social DM message cannot be empty"}
    if not target_url.strip():
        return {"ok": False, "provider": "heyreach", "error": "LinkedIn profile URL is missing"}

    url = "https://api.heyreach.io/api/public/v2/campaign/AddLeadsToCampaign"
    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    full_name = getattr(result, "decision_maker", None) or getattr(result, "name", None) or ""
    first_name, last_name = _split_dm_name(full_name)
    camp_str = str(campaign_id).strip()
    payload = {
        "campaignId": int(camp_str) if camp_str.isdigit() else camp_str,
        "accountLeadPairs": [
            {
                "lead": {
                    "firstName": first_name,
                    "lastName": last_name,
                    "companyName": getattr(result, "name", None) or "",
                    "profileUrl": target_url.strip(),
                    "customUserFields": [{"name": "dm_message", "value": body_clean[:1500]}],
                }
            }
        ],
    }
    resp = httpx.post(url, headers=headers, json=payload, timeout=timeout)
    if resp.status_code >= 400:
        return {
            "ok": False,
            "provider": "heyreach",
            "error": _format_dm_error(resp, "HeyReach"),
        }
    return {"ok": True, "provider": "heyreach", "error": None}


def _try_send_social_api(
    db: Session,
    *,
    provider: str,
    platform: str,
    target_url: str,
    result: Result,
    message_text: str,
    campaign_id_override: str | None = None,
) -> dict[str, Any]:
    prov = (provider or "auto").strip().lower()
    if prov == "heyreach" and platform != "linkedin":
        return {
            "ok": False,
            "configured": False,
            "provider": "heyreach",
            "error": f"HeyReach only supports LinkedIn (got '{platform}').",
        }
    unipile_key = get_messaging_key(db, "unipileApiKey")
    unipile_dsn = get_messaging_key(db, "unipileDsn")
    unipile_acc = get_messaging_key(db, "unipileAccountId")
    heyreach_key = get_messaging_key(db, "heyreachApiKey")
    heyreach_camp = (
        campaign_id_override or get_messaging_key(db, "heyreachCampaignId") or ""
    ).strip()

    chosen: str | None = None
    if prov == "unipile" and unipile_key and unipile_dsn and unipile_acc:
        chosen = "unipile"
    elif prov == "heyreach" and heyreach_key and heyreach_camp:
        chosen = "heyreach"
    elif prov == "auto":
        if platform == "linkedin" and heyreach_key and heyreach_camp:
            chosen = "heyreach"
        elif unipile_key and unipile_dsn and unipile_acc:
            chosen = "unipile"

    if chosen is None:
        return {
            "ok": False,
            "configured": False,
            "provider": prov if prov in {"unipile", "heyreach"} else None,
            "error": "No configured Social DM API provider (Unipile / HeyReach) for this platform.",
        }

    try:
        if chosen == "unipile":
            res = send_unipile_dm(
                api_key=unipile_key or "",
                dsn=unipile_dsn or "",
                account_id=unipile_acc or "",
                target_url=target_url,
                platform=platform,
                message_text=message_text,
            )
        else:
            res = send_heyreach_dm(
                api_key=heyreach_key or "",
                campaign_id=heyreach_camp,
                target_url=target_url,
                result=result,
                message_text=message_text,
            )
        return {**res, "configured": True}
    except httpx.HTTPError as exc:
        return {"ok": False, "configured": True, "provider": chosen, "error": str(exc)}


def execute_social_dm_node(
    db: Session,
    *,
    automation: Automation,
    enrollment_id: uuid.UUID,
    node_id: str,
    result: Result,
    data: dict[str, Any],
    rendered_message: str,
    rendered_title: str,
) -> dict[str, Any]:
    """Execute `social_dm` node: send via API, create manual FollowUpTask, or API+fallback."""
    now = utc_now()
    mode = str(data.get("dmMode") or "api_with_task_fallback").strip().lower()
    if mode not in {"task", "api", "api_with_task_fallback"}:
        mode = "api_with_task_fallback"

    platform_pref = str(data.get("platform") or "auto").strip().lower()
    resolved_platform, target_url = resolve_social_target(result, platform_pref)
    if not resolved_platform:
        resolved_platform = platform_pref if platform_pref in SOCIAL_PLATFORM_PRIORITY else "other"

    skip_if_no_url = data.get("skipIfNoProfileUrl") is not False
    if not target_url and skip_if_no_url and mode == "api":
        return {
            "outcome": "skipped",
            "summary": f"Skipped Social DM: no {resolved_platform} profile URL on lead",
            "details": {"platform": resolved_platform, "mode": mode},
        }

    api_provider_pref = str(data.get("provider") or "auto").strip().lower()
    campaign_override = str(data.get("heyreachCampaignId") or "").strip() or None
    api_result: dict[str, Any] | None = None

    if mode in {"api", "api_with_task_fallback"} and target_url:
        api_result = _try_send_social_api(
            db,
            provider=api_provider_pref,
            platform=resolved_platform,
            target_url=target_url,
            result=result,
            message_text=rendered_message,
            campaign_id_override=campaign_override,
        )
        if api_result.get("ok"):
            return {
                "outcome": "sent",
                "summary": f"Sent {resolved_platform.title()} DM via {api_result.get('provider')}",
                "details": {
                    "platform": resolved_platform,
                    "targetUrl": target_url,
                    "provider": api_result.get("provider"),
                    "mode": mode,
                },
            }
        if mode == "api":
            return {
                "outcome": "failed",
                "summary": f"{resolved_platform.title()} DM failed: {api_result.get('error')}",
                "details": {
                    "platform": resolved_platform,
                    "targetUrl": target_url,
                    "provider": api_result.get("provider"),
                    "error": api_result.get("error"),
                },
            }

    # Manual Follow-Up Task creation (direct task mode or fallback after API error)
    due_in_days = data.get("dueInDays")
    due_at = None
    try:
        if due_in_days is not None and str(due_in_days).strip() != "":
            days = max(0, min(365, int(due_in_days)))
            due_at = now + timedelta(days=days)
    except (TypeError, ValueError):
        due_at = None

    assignee_raw = str(data.get("assignedToUserId") or "").strip()
    assigned_to = None
    if assignee_raw:
        try:
            assigned_to = uuid.UUID(assignee_raw)
        except ValueError:
            assigned_to = None

    fallback_note = None
    if api_result and not api_result.get("ok"):
        fallback_note = f"Fallback to manual task ({api_result.get('error')})"
    elif mode == "api_with_task_fallback" and not target_url:
        fallback_note = f"No {resolved_platform} profile URL on lead; added to manual queue"

    task = FollowUpTask(
        owner_id=automation.owner_id,
        automation_id=automation.id,
        enrollment_id=enrollment_id,
        result_id=result.id,
        node_id=node_id,
        assigned_to_user_id=assigned_to,
        platform=resolved_platform,
        target_url=target_url,
        title=(rendered_title or f"{resolved_platform.title()} DM — {result.name or 'Lead'}")[:255],
        message_text=rendered_message,
        notes=fallback_note,
        status="open",
        api_provider=api_result.get("provider") if api_result else None,
        api_status="failed" if (api_result and api_result.get("configured")) else "manual",
        api_error=api_result.get("error") if api_result else None,
        due_at=due_at,
        created_at=now,
        updated_at=now,
    )
    db.add(task)
    db.flush()

    summary = f"Created {resolved_platform.title()} follow-up task"
    if api_result and api_result.get("configured"):
        summary += f" (API fallback: {api_result.get('provider')})"
    elif api_result and not api_result.get("configured"):
        summary += " (manual queue)"

    return {
        "outcome": "task_created",
        "summary": summary,
        "details": {
            "taskId": str(task.id),
            "platform": resolved_platform,
            "targetUrl": target_url,
            "mode": mode,
            "apiError": api_result.get("error") if api_result else None,
        },
    }
