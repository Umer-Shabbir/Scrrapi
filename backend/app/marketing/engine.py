"""Stateful per-lead workflow execution engine for Marketing Automations.

Supports Sender Pool round-robin rotation, account warmup ramp-up, bounce-rate
circuit breakers, pre-send MX verification, signed one-click unsubscribe links
and headers, spintax variation, A/B Split testing, HTTP/Webhook nodes, and
timezone-aware send windows.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import math
import random
import re
import uuid
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from app.core.runtime_settings import get_score_weights
from app.db.models.lead_set import LeadSet, LeadSetMember
from app.db.models.marketing import (
    ENROLLMENT_RUNNING_STATUSES,
    ENROLLMENT_TERMINAL_STATUSES,
    Automation,
    AutomationEnrollment,
    AutomationMessage,
    AutomationNodeQueue,
    AutomationStepLog,
    EmailAccount,
)
from app.db.models.result import LEAD_STATUSES, Result
from app.db.models.suppression import SuppressionEntry
from app.marketing.alerts import send_marketing_alert
from app.marketing.batching import (
    allocate_batch_seq,
    backfill_missing_queue_rows,
    clone_runtime,
    delete_queue_row,
    effective_cooldown_until,
    fetch_outbox_batches_by_target,
    get_node_batch_settings,
    get_node_runtime,
    is_node_accepting,
    mark_node_batch_completed,
    mark_node_batch_started,
    new_batch_id,
    parse_iso_utc,
    topological_node_order,
    upsert_queue_row,
)
from app.marketing.circuit_breaker import effective_daily_limit
from app.marketing.conditions import (
    ALLOWED_LEAD_CONDITION_FIELDS,
    REPLY_WAIT_RULES,
)
from app.marketing.enrichment.runner import ENRICHMENT_NODE_TYPES, execute_enrichment_node
from app.marketing.graph import (
    ENTRY_NODE_TYPES,
    apply_lead_tag_updates,
    extract_node_account_ids,
    index_graph,
    next_node_id,
    normalize_tag_list,
)
from app.marketing.mailers import MailerError, OutboundEmail, send_for_account
from app.marketing.score_ops import apply_lead_score_op
from app.marketing.sheets_append import execute_sheets_append_node
from app.marketing.social_dm import execute_social_dm_node
from app.marketing.social_scrapers import (
    SOCIAL_SCRAPER_NODE_TYPES,
    execute_social_scraper_node,
)
from app.marketing.time_utils import utc_now
from app.marketing.tokens import build_lead_context, extract_primary_email, render_template
from app.marketing.unsubscribe import build_unsubscribe_url
from app.marketing.whatsapp import extract_whatsapp_phone, send_whatsapp_for_node
from app.scraping.common.email_verify import has_mx_record
from app.scraping.common.generic_email import is_generic_email
from app.scraping.common.lead_score import lead_score
from app.scraping.common.suppression import (
    normalize_domain,
    normalize_email,
    result_is_suppressed,
)

logger = logging.getLogger(__name__)
_MAX_HOPS_PER_TICK = 25


def _parse_hhmm(value: str | None, fallback: time) -> time:
    if not value:
        return fallback
    try:
        hour_s, min_s = str(value).strip().split(":", 1)
        return time(int(hour_s), int(min_s))
    except (ValueError, TypeError):
        return fallback


def _zone(tz_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or "UTC")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def is_within_send_window(automation: Automation, now_utc: datetime) -> bool:
    win = automation.send_window_json or {}
    if not win.get("enabled"):
        return True
    tz = _zone(automation.timezone)
    local_dt = now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
    allowed_days = win.get("days")
    if allowed_days is None:
        allowed_days = [0, 1, 2, 3, 4]
    if local_dt.weekday() not in allowed_days:
        return False
    start_t = _parse_hhmm(win.get("startHour"), time(9, 0))
    end_t = _parse_hhmm(win.get("endHour"), time(17, 0))
    if start_t == end_t:
        return True
    if start_t < end_t:
        return start_t <= local_dt.time() < end_t
    return local_dt.time() >= start_t or local_dt.time() < end_t


def next_window_start(automation: Automation, after_utc: datetime) -> datetime:
    win = automation.send_window_json or {}
    if not win.get("enabled"):
        return after_utc
    tz = _zone(automation.timezone)
    allowed_days = set(win.get("days") if win.get("days") is not None else [0, 1, 2, 3, 4])
    if not allowed_days:
        return after_utc + timedelta(days=1)

    start_t = _parse_hhmm(win.get("startHour"), time(9, 0))
    local_now = after_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)

    if is_within_send_window(automation, after_utc):
        return after_utc

    for day_offset in range(0, 15):
        candidate_date = local_now.date() + timedelta(days=day_offset)
        if candidate_date.weekday() not in allowed_days:
            continue
        candidate_local = datetime.combine(candidate_date, start_t, tzinfo=tz)
        if candidate_local >= local_now:
            return candidate_local.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return after_utc + timedelta(hours=1)


def _load_suppression_entries(db: Session) -> list[tuple[str, str]]:
    rows = db.execute(select(SuppressionEntry.kind, SuppressionEntry.value)).all()
    entries: list[tuple[str, str]] = []
    for kind, value in rows:
        if kind == "domain":
            entries.append((kind, normalize_domain(value)))
        elif kind == "email":
            entries.append((kind, normalize_email(value)))
        else:
            entries.append((kind, value))
    return entries


def _is_suppressed_lead(
    automation: Automation,
    result: Result,
    suppression_entries: list[tuple[str, str]],
) -> bool:
    if not automation.respect_suppression:
        return False
    if result.suppressed:
        return True
    return result_is_suppressed(result, suppression_entries)


def _find_start_node_id(graph: dict[str, Any]) -> str | None:
    for node in graph.get("nodes") or []:
        if isinstance(node, dict) and node.get("type") == "start":
            return str(node.get("id"))
    return None


def _log_step(
    db: Session,
    *,
    automation_id: uuid.UUID,
    enrollment_id: uuid.UUID,
    node_id: str,
    node_type: str,
    outcome: str,
    summary: str,
    details: dict[str, Any] | None = None,
    now_utc: datetime | None = None,
) -> None:
    db.add(
        AutomationStepLog(
            automation_id=automation_id,
            enrollment_id=enrollment_id,
            node_id=node_id,
            node_type=node_type,
            outcome=outcome,
            summary=summary[:500],
            details_json=details or {},
            created_at=now_utc or utc_now(),
        )
    )


def sync_enrollments(
    db: Session,
    automation: Automation,
    *,
    now_utc: datetime | None = None,
) -> int:
    if not automation.lead_set_id:
        return 0
    now = now_utc or utc_now()
    start_id = _find_start_node_id(automation.graph_json or {})
    if not start_id:
        return 0

    existing_keys = set(
        db.execute(
            select(AutomationEnrollment.dedupe_key).where(
                AutomationEnrollment.automation_id == automation.id
            )
        )
        .scalars()
        .all()
    )

    members = db.execute(
        select(LeadSetMember, Result)
        .join(Result, Result.id == LeadSetMember.result_id)
        .where(LeadSetMember.lead_set_id == automation.lead_set_id)
        .order_by(LeadSetMember.added_at.asc())
    ).all()

    suppression_entries = _load_suppression_entries(db) if automation.respect_suppression else []
    enrolled = 0
    for idx, (member, result) in enumerate(members):
        if member.dedupe_key in existing_keys:
            continue
        existing_keys.add(member.dedupe_key)
        suppressed = _is_suppressed_lead(automation, result, suppression_entries)
        primary_email = extract_primary_email(result.email)

        enrollment = AutomationEnrollment(
            automation_id=automation.id,
            result_id=result.id,
            dedupe_key=member.dedupe_key,
            recipient_email=primary_email,
            status="suppressed" if suppressed else "pending",
            current_node_id=start_id,
            node_state_json=(
                {}
                if suppressed
                else {
                    "_queue": {
                        "state": "inbox",
                        "enqueuedAt": now.isoformat(),
                        "itemIndex": idx,
                    }
                }
            ),
            next_execute_at=None if suppressed else now,
            enrolled_at=now,
            completed_at=now if suppressed else None,
            updated_at=now,
        )
        db.add(enrollment)
        db.flush()
        if not suppressed and start_id:
            upsert_queue_row(
                db,
                automation_id=automation.id,
                enrollment=enrollment,
                state="inbox",
                target_node_id=start_id,
                item_index=idx,
                next_execute_at=now,
                enqueued_at=now,
                now_utc=now,
            )
        if suppressed:
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=start_id or "start",
                node_type="start",
                outcome="suppressed",
                summary="Skipped on enrollment because lead is suppressed",
                now_utc=now,
            )
        else:
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=start_id or "start",
                node_type="start",
                outcome="entered",
                summary=f"Enrolled lead ({primary_email or 'no email'})",
                now_utc=now,
            )
        enrolled += 1

    automation.last_synced_at = now
    db.commit()
    return enrolled


def _lead_matches_schedule_filter(
    result: Result,
    filter_rule: str,
    filter_value: str,
    score_weights: dict[str, int] | None,
) -> bool:
    rule = (filter_rule or "all").strip().lower()
    val = (filter_value or "").strip().lower()
    if rule in {"", "all"}:
        return True
    tags_lower = {t.strip().lower() for t in (result.tags or "").split(",") if t.strip()}
    if rule == "missing_ssl":
        return "no-ssl" in tags_lower or bool(
            result.website and result.website.strip().lower().startswith("http://")
        )
    if rule == "missing_email":
        return not (result.email and result.email.strip())
    if rule == "missing_phone":
        return not (
            (result.phone and result.phone.strip())
            or (result.mobile_phone and result.mobile_phone.strip())
        )
    if rule == "is_unclaimed":
        return bool(result.is_unclaimed)
    if rule == "has_tag":
        return bool(val) and val in tags_lower
    if rule == "not_has_tag":
        return bool(val) and val not in tags_lower
    if rule == "status_equals":
        return bool(val) and (result.status or "").strip().lower() == val
    if rule == "score_lte":
        try:
            thr = float(val) if val else 50.0
        except ValueError:
            return False
        if not math.isfinite(thr):
            return False
        return lead_score(result, score_weights)["value"] <= thr
    if rule == "score_gte":
        try:
            thr = float(val) if val else 50.0
        except ValueError:
            return False
        if not math.isfinite(thr):
            return False
        return lead_score(result, score_weights)["value"] >= thr
    if rule == "has_whatsapp":
        phone, _ = extract_whatsapp_phone(result, fallback_mobile=False, fallback_phone=False)
        return bool(phone)
    return False


def _make_schedule_dedupe_key(
    node_id: str, member_key: str, *, bucket: str | None
) -> str:
    raw = (
        f"sched:{node_id}:{bucket}:{member_key}"
        if bucket
        else f"sched:{node_id}:{member_key}"
    )
    if len(raw) <= 128:
        return raw
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    prefix = f"sched:{node_id[:12]}:{bucket}:" if bucket else f"sched:{node_id[:12]}:"
    return f"{prefix}{digest}"[:128]


def sync_schedule_triggers(
    db: Session,
    automation: Automation,
    *,
    now_utc: datetime | None = None,
    force: bool = False,
    node_id: str | None = None,
) -> int:
    """Evaluate due `schedule_trigger` nodes and batch-enroll matching leads."""
    from croniter import croniter

    from app.core.scheduling import next_run_after

    now = now_utc or utc_now()
    nodes_by_id, _ = index_graph(automation.graph_json or {})
    trigger_nodes = [
        (nid, n)
        for nid, n in nodes_by_id.items()
        if str(n.get("type") or "") == "schedule_trigger" and (node_id is None or nid == node_id)
    ]
    if not trigger_nodes:
        return 0

    runtime = clone_runtime(automation)
    score_weights = get_score_weights(db)
    suppression_entries = _load_suppression_entries(db) if automation.respect_suppression else []
    enrolled_total = 0
    runtime_dirty = False

    for nid, node in trigger_nodes:
        data = node.get("data") or {}
        n_rt = get_node_runtime(runtime, nid)
        if n_rt.get("paused") and not force:
            continue

        cron_expr = str(data.get("cronExpression") or "").strip()
        if not cron_expr or len(cron_expr.split()) != 5 or not croniter.is_valid(cron_expr):
            n_rt["lastError"] = (
                "Missing cron expression"
                if not cron_expr
                else f"Invalid cron expression '{cron_expr}'"
            )
            runtime_dirty = True
            continue

        tz_name = str(data.get("timezone") or automation.timezone or "UTC").strip() or "UTC"
        try:
            ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            n_rt["lastError"] = f"Unknown timezone '{tz_name}'"
            runtime_dirty = True
            if not force:
                continue
            tz_name = "UTC"

        next_run_raw = n_rt.get("nextRunAt")
        next_run_dt = parse_iso_utc(next_run_raw) if next_run_raw else None

        if not force:
            if next_run_dt is None:
                if not data.get("runOnActivate"):
                    try:
                        nxt_dt = next_run_after(cron_expr, tz_name, now)
                        n_rt["nextRunAt"] = nxt_dt.isoformat()
                        n_rt["lastError"] = None
                        runtime_dirty = True
                    except Exception as exc:  # noqa: BLE001
                        n_rt["lastError"] = f"Schedule error: {exc}"[:200]
                        runtime_dirty = True
                    continue
            elif next_run_dt > now:
                continue

        lead_set_id = automation.lead_set_id
        raw_ls = str(data.get("leadSetId") or "").strip()
        if raw_ls:
            try:
                candidate_ls_id = uuid.UUID(raw_ls)
            except ValueError:
                n_rt["lastError"] = "Invalid Lead Set ID configured"
                runtime_dirty = True
                continue
            owned_ls = db.execute(
                select(LeadSet.id).where(
                    LeadSet.id == candidate_ls_id,
                    LeadSet.owner_id == automation.owner_id,
                )
            ).scalar_one_or_none()
            if owned_ls is None:
                n_rt["lastError"] = "Configured Lead Set was not found or not accessible"
                runtime_dirty = True
                continue
            lead_set_id = owned_ls
        if not lead_set_id:
            n_rt["lastError"] = "No Lead Set assigned for this schedule trigger"
            runtime_dirty = True
            continue

        try:
            n_rt["nextRunAt"] = next_run_after(cron_expr, tz_name, now).isoformat()
            n_rt["lastError"] = None
        except Exception as exc:  # noqa: BLE001
            n_rt["nextRunAt"] = (now + timedelta(hours=1)).isoformat()
            n_rt["lastError"] = f"Schedule error: {exc}"[:200]
        n_rt["lastRunAt"] = now.isoformat()
        runtime_dirty = True

        members = db.execute(
            select(LeadSetMember, Result)
            .join(Result, Result.id == LeadSetMember.result_id)
            .where(LeadSetMember.lead_set_id == lead_set_id)
            .order_by(LeadSetMember.added_at.asc())
        ).all()

        filter_rule = str(data.get("filterRule") or "all")
        filter_value = str(data.get("filterValue") or "")
        allow_reenroll = data.get("allowReenroll") is not False
        raw_limit = data.get("batchLimit")
        try:
            batch_limit = int(raw_limit) if raw_limit not in (None, "") else 500
        except (TypeError, ValueError):
            batch_limit = 500
        batch_limit = max(1, min(10_000, batch_limit))

        bucket = now.strftime("%Y%m%d%H%M")
        existing_keys = set(
            db.execute(
                select(AutomationEnrollment.dedupe_key).where(
                    AutomationEnrollment.automation_id == automation.id
                )
            )
            .scalars()
            .all()
        )
        active_result_ids = set(
            db.execute(
                select(AutomationEnrollment.result_id).where(
                    AutomationEnrollment.automation_id == automation.id,
                    AutomationEnrollment.status.in_(tuple(ENROLLMENT_RUNNING_STATUSES)),
                )
            )
            .scalars()
            .all()
        )

        node_enrolled = 0
        for idx, (member, result) in enumerate(members):
            if node_enrolled >= batch_limit:
                break
            if result.id in active_result_ids:
                continue
            if not _lead_matches_schedule_filter(result, filter_rule, filter_value, score_weights):
                continue
            dedupe_key = _make_schedule_dedupe_key(
                nid,
                member.dedupe_key,
                bucket=bucket if allow_reenroll else None,
            )
            if dedupe_key in existing_keys:
                continue
            existing_keys.add(dedupe_key)
            active_result_ids.add(result.id)

            if _is_suppressed_lead(automation, result, suppression_entries):
                continue
            primary_email = extract_primary_email(result.email)
            enrollment = AutomationEnrollment(
                automation_id=automation.id,
                result_id=result.id,
                dedupe_key=dedupe_key,
                recipient_email=primary_email,
                status="pending",
                current_node_id=nid,
                node_state_json={
                    "_queue": {
                        "state": "inbox",
                        "enqueuedAt": now.isoformat(),
                        "itemIndex": idx,
                    },
                    "scheduleTrigger": {
                        "nodeId": nid,
                        "cron": cron_expr,
                        "bucket": bucket,
                        "filterRule": filter_rule,
                    },
                },
                next_execute_at=now,
                enrolled_at=now,
                updated_at=now,
            )
            db.add(enrollment)
            db.flush()
            upsert_queue_row(
                db,
                automation_id=automation.id,
                enrollment=enrollment,
                state="inbox",
                target_node_id=nid,
                item_index=idx,
                next_execute_at=now,
                enqueued_at=now,
                now_utc=now,
            )
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=nid,
                node_type="schedule_trigger",
                outcome="enrolled",
                summary=f"Scheduled enrollment ({cron_expr}, filter={filter_rule})",
                details={"bucket": bucket, "filterRule": filter_rule},
                now_utc=now,
            )
            node_enrolled += 1
            enrolled_total += 1

        n_rt["lastEnrolledCount"] = node_enrolled

    if runtime_dirty:
        automation.node_runtime_json = runtime
        db.commit()
    elif enrolled_total > 0:
        db.commit()
    return enrolled_total


def can_account_send(account: EmailAccount, now_utc: datetime) -> tuple[bool, datetime | None]:
    if account.status != "connected":
        return False, now_utc + timedelta(minutes=15)

    today = now_utc.date()
    if account.sent_today_date != today:
        account.sent_today_count = 0
        account.sent_today_date = today

    daily_cap = effective_daily_limit(account, now_utc)
    if daily_cap > 0 and account.sent_today_count >= daily_cap:
        tomorrow = datetime.combine(today + timedelta(days=1), time(0, 1))
        return False, tomorrow

    if account.min_send_interval_s > 0 and account.last_sent_at is not None:
        ready_at = account.last_sent_at + timedelta(seconds=account.min_send_interval_s)
        if ready_at > now_utc:
            return False, ready_at

    return True, None


def _select_sender_account(
    db: Session,
    automation: Automation,
    enrollment: AutomationEnrollment,
    data: dict[str, Any],
    now_utc: datetime,
) -> tuple[EmailAccount | None, datetime | None, str | None]:
    """Select an eligible account from the node's sender pool (round-robin rotation).

    Returns `(account, retry_at, fatal_error)`.
    """
    acc_ids = extract_node_account_ids(data)
    if not acc_ids:
        return None, None, "No email sender account configured"

    pool: list[EmailAccount] = []
    for raw in acc_ids:
        try:
            aid = uuid.UUID(raw)
        except ValueError:
            continue
        acc = db.get(EmailAccount, aid)
        if acc is not None and acc.owner_id == automation.owner_id:
            pool.append(acc)

    if not pool:
        return None, None, "Configured email account(s) not found"

    # Keep thread replies pinned to the same sender when possible
    if data.get("replyInThread") and enrollment.last_account_id:
        pinned = next((a for a in pool if a.id == enrollment.last_account_id), None)
        if pinned is not None:
            allowed, retry_at = can_account_send(pinned, now_utc)
            if allowed:
                return pinned, None, None

    # Round-robin across the sender pool
    start_idx = int(automation.rotation_index or 0) % len(pool)
    earliest_retry: datetime | None = None
    for offset in range(len(pool)):
        idx = (start_idx + offset) % len(pool)
        candidate = pool[idx]
        allowed, retry_at = can_account_send(candidate, now_utc)
        if allowed:
            db.execute(
                update(Automation)
                .where(Automation.id == automation.id)
                .values(rotation_index=(idx + 1) % len(pool))
            )
            automation.rotation_index = (idx + 1) % len(pool)
            return candidate, None, None
        if retry_at and (earliest_retry is None or retry_at < earliest_retry):
            earliest_retry = retry_at

    return None, earliest_retry or (now_utc + timedelta(minutes=5)), None


def evaluate_condition(
    data: dict[str, Any],
    enrollment: AutomationEnrollment,
    result: Result,
    score_weights: dict[str, Any] | None = None,
    db: Session | None = None,
) -> bool:
    rule = str(data.get("ruleType") or "")
    field_name = str(data.get("field") or "").strip()
    expected = str(data.get("value") or "").strip()
    node_state = enrollment.node_state_json or {}
    last = node_state.get("last_node") or {}
    last_outcome = str(last.get("outcome") or "")
    tags_lower = [t.strip().lower() for t in (result.tags or "").split(",") if t.strip()]

    # Email / Reply rules
    if rule == "has_replied":
        return enrollment.replied_at is not None
    if rule == "not_replied":
        return enrollment.replied_at is None
    if rule == "has_bounced":
        return enrollment.bounced_at is not None
    if rule == "reply_contains":
        if enrollment.replied_at is None or db is None or not expected:
            return False
        inbounds = (
            db.execute(
                select(AutomationMessage)
                .where(
                    AutomationMessage.enrollment_id == enrollment.id,
                    AutomationMessage.direction == "inbound",
                )
                .order_by(AutomationMessage.sent_at.desc())
                .limit(10)
            )
            .scalars()
            .all()
        )
        needle = expected.lower()
        return any(
            needle in f"{msg.subject or ''} {msg.body_text or ''}".lower()
            for msg in inbounds
        )
    if rule == "email_sent_ok":
        return last_outcome == "sent" or bool(
            last.get("ok") is True and last.get("type") in {"send_gmail", "send_smtp"}
        )
    if rule == "email_send_failed":
        return last_outcome == "failed" or bool(
            last.get("ok") is False and last.get("type") in {"send_gmail", "send_smtp"}
        )
    if rule == "emails_sent_gte":
        if db is None:
            return False
        try:
            threshold_n = int(expected or 1)
        except ValueError:
            return False
        cnt = (
            db.scalar(
                select(func.count())
                .select_from(AutomationMessage)
                .where(
                    AutomationMessage.enrollment_id == enrollment.id,
                    AutomationMessage.direction == "outbound",
                    AutomationMessage.status.in_(("sent", "replied", "bounced")),
                )
            )
            or 0
        )
        return cnt >= threshold_n

    # Webhook outcomes (scoped to webhook node so send_gmail ok=True never false-matches)
    if rule == "webhook_succeeded":
        return last_outcome == "webhook_sent" or bool(
            last.get("ok") is True and last.get("type") == "webhook"
        )
    if rule == "webhook_failed":
        return (last_outcome == "failed" and last.get("type") == "webhook") or bool(
            last.get("ok") is False and last.get("type") == "webhook"
        )
    if rule == "webhook_status_equals":
        return str(last.get("statusCode") or "") == expected
    if rule == "webhook_response_contains":
        return bool(
            expected and expected.lower() in str(last.get("responseText") or "").lower()
        )

    # Parent enrichment outcomes
    if rule == "parent_enriched":
        return last_outcome == "enriched"
    if rule == "parent_skipped":
        return last_outcome == "skipped"
    if rule == "parent_failed":
        return last_outcome == "failed"
    if rule == "social_needs_reauth":
        return last_outcome == "needs_reauth"
    if rule == "social_rate_limited":
        return last_outcome == "rate_limited"

    # Specialized enrichment rules
    if rule == "email_is_generic":
        primary = extract_primary_email(result.email)
        return not primary or is_generic_email(primary)
    if rule == "email_is_personal":
        primary = extract_primary_email(result.email)
        return bool(primary) and not is_generic_email(primary)
    if rule == "mx_valid":
        if last.get("type") == "verify_email_mx" and last.get("branch") in {"valid", "invalid"}:
            return last.get("branch") == "valid"
        primary = extract_primary_email(result.email)
        if not primary or "@" not in primary:
            return False
        return has_mx_record(primary.split("@", 1)[1])
    if rule == "mx_invalid":
        if last.get("type") == "verify_email_mx" and last.get("branch") in {"valid", "invalid"}:
            return last.get("branch") == "invalid"
        primary = extract_primary_email(result.email)
        if not primary or "@" not in primary:
            return True
        return not has_mx_record(primary.split("@", 1)[1])
    if rule == "site_audit_has_issue":
        return expected.lower() in tags_lower
    if rule == "site_audit_passed":
        audit_tags = {
            "no-ssl",
            "slow-site",
            "not-mobile-friendly",
            "no-analytics",
            "no-booking-form",
            "broken-site",
            "no-website",
        }
        return not any(t in audit_tags for t in tags_lower)
    if rule == "ai_qualified":
        return last.get("branch") == "qualified"
    if rule == "ai_disqualified":
        return last.get("branch") == "disqualified"

    # A/B split variant
    if rule == "in_variant":
        return (enrollment.variant or "").lower() == expected.lower()

    # General lead fields & scoring (allowlisted attributes only)
    if rule == "has_field":
        if field_name not in ALLOWED_LEAD_CONDITION_FIELDS:
            return False
        val = getattr(result, field_name, None)
        return bool(val and str(val).strip())
    if rule == "field_empty":
        if field_name not in ALLOWED_LEAD_CONDITION_FIELDS:
            return True
        val = getattr(result, field_name, None)
        return not (val and str(val).strip())
    if rule == "field_contains":
        if field_name not in ALLOWED_LEAD_CONDITION_FIELDS:
            return False
        val = getattr(result, field_name, None)
        return bool(val and expected.lower() in str(val).lower())
    if rule == "field_equals":
        if field_name not in ALLOWED_LEAD_CONDITION_FIELDS:
            return False
        val = getattr(result, field_name, None)
        return bool(val is not None and str(val).strip().lower() == expected.lower())
    if rule == "tag_contains":
        return expected.lower() in tags_lower
    if rule == "tag_not_contains":
        return expected.lower() not in tags_lower
    if rule == "status_equals":
        return (result.status or "").lower() == expected.lower()
    if rule == "is_unclaimed":
        return bool(result.is_unclaimed)
    if rule == "is_suppressed":
        return bool(result.suppressed)
    if rule == "rating_gte":
        try:
            threshold = float(expected or 0)
        except ValueError:
            return False
        return result.rating is not None and result.rating >= threshold
    if rule == "rating_lte":
        try:
            threshold = float(expected or 5)
        except ValueError:
            return False
        return result.rating is not None and result.rating <= threshold
    if rule == "reviews_gte":
        try:
            threshold_r = int(expected or 0)
        except ValueError:
            return False
        return result.reviews_count is not None and result.reviews_count >= threshold_r
    if rule == "score_gte":
        try:
            threshold = float(expected or 0)
        except ValueError:
            return False
        return lead_score(result, score_weights)["value"] >= threshold
    if rule == "score_lte":
        try:
            threshold = float(expected or 100)
        except ValueError:
            return False
        return lead_score(result, score_weights)["value"] <= threshold
    if rule == "sentiment_equals":
        return (result.sentiment_label or "").lower() == expected.lower()
    return False


def _compute_delay_delta(data: dict[str, Any]) -> timedelta:
    try:
        amount = max(0.0, float(data.get("amount") or 0))
    except (TypeError, ValueError):
        amount = 0.0
    unit = str(data.get("unit") or "hours").lower()
    if unit == "minutes":
        base_s = amount * 60.0
    elif unit == "days":
        base_s = amount * 86400.0
    else:
        base_s = amount * 3600.0

    try:
        j_min = max(0.0, float(data.get("jitterMinMinutes") or 0)) * 60.0
    except (TypeError, ValueError):
        j_min = 0.0
    try:
        j_max = max(0.0, float(data.get("jitterMaxMinutes") or 0)) * 60.0
    except (TypeError, ValueError):
        j_max = 0.0
    jitter_s = random.uniform(j_min, j_max) if j_max > 0 and j_max >= j_min else 0.0
    return timedelta(seconds=max(0.0, base_s + jitter_s))


def _max_delay_delta(data: dict[str, Any]) -> timedelta:
    """Maximum possible delay duration including jitter (for live-shortening ceiling)."""
    try:
        amount = max(0.0, float(data.get("amount") or 0))
    except (TypeError, ValueError):
        amount = 0.0
    unit = str(data.get("unit") or "hours").lower()
    mult = 60.0 if unit == "minutes" else (86400.0 if unit == "days" else 3600.0)
    try:
        j_max = max(0.0, float(data.get("jitterMaxMinutes") or 0)) * 60.0
    except (TypeError, ValueError):
        j_max = 0.0
    return timedelta(seconds=max(0.0, amount * mult + j_max))


def _latest_outbound_message(
    db: Session, enrollment_id: uuid.UUID
) -> AutomationMessage | None:
    return (
        db.execute(
            select(AutomationMessage)
            .where(
                AutomationMessage.enrollment_id == enrollment_id,
                AutomationMessage.direction == "outbound",
                AutomationMessage.status.in_(("sent", "replied")),
            )
            .order_by(AutomationMessage.sent_at.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )


def _complete_enrollment(
    db: Session,
    automation: Automation,
    enrollment: AutomationEnrollment,
    node_id: str,
    node_type: str,
    summary: str,
    now_utc: datetime,
) -> None:
    clean_summary = str(summary or "").strip() or "Completed sequence"
    enrollment.status = "completed"
    enrollment.current_node_id = node_id
    enrollment.next_execute_at = None
    enrollment.completed_at = now_utc
    enrollment.updated_at = now_utc
    node_state = dict(enrollment.node_state_json or {})
    node_state["last_node"] = {
        "id": node_id,
        "type": node_type,
        "outcome": "completed",
        "summary": clean_summary,
    }
    enrollment.node_state_json = node_state
    _log_step(
        db,
        automation_id=automation.id,
        enrollment_id=enrollment.id,
        node_id=node_id,
        node_type=node_type,
        outcome="completed",
        summary=clean_summary,
        now_utc=now_utc,
    )


def _pick_ab_variant(
    automation: Automation, data: dict[str, Any], db: Session | None = None
) -> str:
    raw = data.get("variantAPercent")
    try:
        pct_a = int(raw) if raw is not None and raw != "" else 50
    except (TypeError, ValueError):
        pct_a = 50
    pct_a = max(1, min(99, pct_a))
    if db is not None:
        db.execute(
            update(Automation)
            .where(Automation.id == automation.id)
            .values(ab_counter=func.coalesce(Automation.ab_counter, 0) + 1)
        )
        new_val = db.scalar(select(Automation.ab_counter).where(Automation.id == automation.id))
        counter = max(0, int(new_val or 1) - 1)
        automation.ab_counter = int(new_val or 1)
    else:
        counter = int(automation.ab_counter or 0)
        automation.ab_counter = counter + 1
    bucket = (counter * 37) % 100  # gcd(37, 100) == 1 -> exact split per 100 leads
    return "a" if bucket < pct_a else "b"


def _fire_webhook_node(
    automation: Automation,
    enrollment: AutomationEnrollment,
    result: Result,
    data: dict[str, Any],
) -> tuple[bool, str, int | None, str, list[str]]:
    from app.marketing.webhook import (
        ALLOWED_WEBHOOK_SAVE_FIELDS,
        VALID_WEBHOOK_METHODS,
        build_webhook_body,
        clamp_webhook_timeout,
        extract_json_path,
        format_webhook_mapped_value,
        parse_webhook_headers,
        validate_webhook_url,
    )

    url, url_err = validate_webhook_url(data.get("url"), resolve_dns=True)
    if url_err or not url:
        return False, url_err or "Invalid webhook URL", None, "", []
    method = str(data.get("method") or "POST").strip().upper()
    if method not in VALID_WEBHOOK_METHODS:
        return False, f"Unsupported webhook method '{method}'", None, "", []
    ctx = build_lead_context(result)
    ctx.update(
        {
            "automation_name": automation.name,
            "recipient_email": enrollment.recipient_email or ctx.get("email", ""),
            "variant": enrollment.variant or "",
            "enrollment_status": enrollment.status,
        }
    )

    parsed_headers, hdr_err = parse_webhook_headers(data.get("headersJson"), ctx)
    if hdr_err:
        return False, hdr_err, None, "", []
    headers = dict(parsed_headers)
    if not any(k.lower() == "content-type" for k in headers):
        headers["Content-Type"] = "application/json"

    default_payload = {
        "event": "marketing.webhook_node",
        "automation": automation.name,
        "lead": ctx,
        "variant": enrollment.variant,
    }
    body_obj, _ = build_webhook_body(data.get("bodyJson"), ctx, default_payload)
    timeout_s = clamp_webhook_timeout(data.get("timeoutSeconds"))
    overwrite = bool(data.get("overwrite", True))

    max_resp_bytes = 512 * 1024
    try:
        with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
            if hasattr(client, "stream"):
                with client.stream(method, url, json=body_obj, headers=headers) as resp:
                    status_code = resp.status_code if isinstance(resp.status_code, int) else 0
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes():
                        if not chunk:
                            continue
                        rem = max_resp_bytes - total
                        if rem <= 0:
                            break
                        chunks.append(chunk[:rem])
                        total += min(len(chunk), rem)
                    raw_body = b"".join(chunks)
                resp_text = raw_body.decode("utf-8", errors="replace")[:1000]
                parsed_bytes: bytes | None = raw_body
            else:
                resp = client.request(method, url, json=body_obj, headers=headers)
                resp_text = str(resp.text if isinstance(resp.text, str) else "")[:1000]
                status_code = resp.status_code if isinstance(resp.status_code, int) else 0
                parsed_bytes = None
        if 300 <= status_code < 400:
            return (
                False,
                f"Webhook redirected (HTTP {status_code}, redirects disabled)",
                status_code,
                resp_text,
                [],
            )
        if status_code >= 400:
            snippet = " ".join(resp_text.split())[:120]
            detail = f"Webhook returned HTTP {status_code}"
            if snippet:
                detail = f"{detail}: {snippet}"
            return False, detail, status_code, resp_text, []
        # Optional JSON response mapping back onto the lead (lookup enrichment)
        saved_fields: list[str] = []
        resp_map = data.get("saveResponseFields")
        if isinstance(resp_map, dict) and resp_map:
            try:
                parsed = json.loads(parsed_bytes) if parsed_bytes is not None else resp.json()
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict):
                allowed_fields = set(ALLOWED_WEBHOOK_SAVE_FIELDS)
                for lead_field, json_key in resp_map.items():
                    if lead_field not in allowed_fields or not json_key:
                        continue
                    if not overwrite and str(getattr(result, lead_field, None) or "").strip():
                        continue
                    mapped = format_webhook_mapped_value(
                        extract_json_path(parsed, str(json_key).strip())
                    )
                    if mapped is not None:
                        setattr(result, lead_field, mapped)
                        saved_fields.append(lead_field)
        summary = f"{method} {url} ({status_code})"
        if saved_fields:
            summary = f"{summary} · saved {', '.join(saved_fields)}"
        return True, summary, status_code, resp_text, saved_fields
    except Exception as exc:  # noqa: BLE001
        return False, f"Webhook error: {exc}", None, "", []


def _execute_single_node_step(
    db: Session,
    *,
    automation: Automation,
    enrollment: AutomationEnrollment,
    result: Result,
    node_id: str,
    node: dict[str, Any],
    outgoing_by_source: dict[str, list[dict]],
    score_weights: dict[str, Any],
    now_utc: datetime,
) -> tuple[str, Any, str, str]:
    """Execute one node for one enrollment without jumping downstream.

    Returns `(kind, target_or_time, handle_or_empty, outcome_label)` where `kind` is:
    - `"moved"`: completed this node; target is next node ID, handle is edge handle
    - `"waiting_node"`: waiting on item-level timer (does NOT hold node batch slot)
    - `"retry_in_batch"`: still inside active batch (rate limit / send window / retry)
    - `"terminal"`: enrollment reached a terminal status (`outcome_label` is status)
    """
    ntype = str(node.get("type") or "")
    data = node.get("data") or {}
    node_state = dict(enrollment.node_state_json or {})

    if ntype in ENTRY_NODE_TYPES:
        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            label = "Schedule Trigger" if ntype == "schedule_trigger" else "Start"
            _complete_enrollment(
                db, automation, enrollment, node_id, ntype, f"No steps after {label}", now_utc
            )
            return ("terminal", None, "", "completed")
        enrollment.status = "active"
        enrollment.updated_at = now_utc
        return ("moved", nxt, "default", "active")

    if ntype == "stop":
        label = str(data.get("label") or "").strip() or "Completed sequence"
        _complete_enrollment(db, automation, enrollment, node_id, ntype, label, now_utc)
        return ("terminal", None, "", "completed")

    if ntype == "ab_split":
        ab_key = f"ab_variant:{node_id}"
        saved = str(node_state.get(ab_key) or "").lower()
        if saved in {"a", "b"}:
            variant = saved
        else:
            variant = _pick_ab_variant(automation, data, db=db)
            node_state[ab_key] = variant
        enrollment.variant = variant
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": f"split_{variant}",
            "branch": variant,
        }
        enrollment.node_state_json = node_state
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome=f"split_{variant}",
            summary=f"Assigned to Variant {variant.upper()}",
            details={"variant": variant},
            now_utc=now_utc,
        )
        nxt = next_node_id(outgoing_by_source, node_id, variant)
        if not nxt:
            _complete_enrollment(
                db,
                automation,
                enrollment,
                node_id,
                ntype,
                f"Ended on Variant {variant.upper()} (branch not connected)",
                now_utc,
            )
            return ("terminal", None, variant, "completed")
        return ("moved", nxt, variant, "active")

    if ntype == "webhook":
        ok, summary, status_code, resp_text, saved_fields = _fire_webhook_node(
            automation, enrollment, result, data
        )
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": "webhook_sent" if ok else "failed",
            "ok": ok,
            "statusCode": status_code,
            "responseText": resp_text,
            "savedFields": saved_fields,
        }
        enrollment.node_state_json = node_state
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome="webhook_sent" if ok else "failed",
            summary=summary,
            now_utc=now_utc,
        )
        if not ok:
            enrollment.last_error = summary[:500]
        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db, automation, enrollment, node_id, ntype, "Completed after webhook", now_utc
            )
            return ("terminal", None, "", "completed")
        return ("moved", nxt, "default", "active")

    if ntype in ENRICHMENT_NODE_TYPES:
        outcome, summary, branch = execute_enrichment_node(
            db,
            automation=automation,
            result=result,
            node_type=ntype,
            data=data,
        )
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": outcome,
            "branch": branch,
            "summary": summary,
        }
        enrollment.node_state_json = node_state
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome=outcome,
            summary=summary,
            details={"branch": branch} if branch else {},
            now_utc=now_utc,
        )
        nxt = (
            next_node_id(outgoing_by_source, node_id, branch)
            if branch
            else next_node_id(outgoing_by_source, node_id)
        )
        if not nxt:
            _complete_enrollment(
                db,
                automation,
                enrollment,
                node_id,
                ntype,
                f"Completed after {ntype}" + (f" ({branch})" if branch else ""),
                now_utc,
            )
            return ("terminal", None, branch or "", "completed")
        enrollment.status = "active"
        enrollment.updated_at = now_utc
        db.flush()
        return ("moved", nxt, branch or "default", "active")

    if ntype == "delay":
        wait_key = f"delay_until:{node_id}"
        entered_key = f"delay_entered:{node_id}"
        wake_raw = node_state.get(wait_key)
        wake_at = parse_iso_utc(wake_raw) if wake_raw else None
        if wake_at is None:
            wake_at = now_utc + _compute_delay_delta(data)
            if data.get("waitForSendWindow"):
                wake_at = next_window_start(automation, wake_at)
            node_state[wait_key] = wake_at.isoformat()
            node_state[entered_key] = now_utc.isoformat()
            enrollment.node_state_json = node_state
            enrollment.status = "waiting"
            enrollment.next_execute_at = wake_at
            enrollment.updated_at = now_utc
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=node_id,
                node_type=ntype,
                outcome="waiting",
                summary=f"Waiting until {wake_at.isoformat()}Z",
                details={"wakeAt": wake_at.isoformat()},
                now_utc=now_utc,
            )
            return ("waiting_node", wake_at, "", "waiting")

        # Honor live delay shortening if the user lowered amount/jitter while leads waited
        entered_at = parse_iso_utc(node_state.get(entered_key))
        if entered_at is not None and not data.get("waitForSendWindow"):
            ceiling = entered_at + _max_delay_delta(data)
            if ceiling < wake_at:
                wake_at = ceiling
        if now_utc < wake_at:
            enrollment.status = "waiting"
            enrollment.next_execute_at = wake_at
            return ("waiting_node", wake_at, "", "waiting")

        node_state.pop(wait_key, None)
        node_state.pop(entered_key, None)
        enrollment.node_state_json = node_state
        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db, automation, enrollment, node_id, ntype, "Finished after delay", now_utc
            )
            return ("terminal", None, "", "completed")
        enrollment.status = "active"
        return ("moved", nxt, "default", "active")

    if ntype == "condition":
        matched = evaluate_condition(data, enrollment, result, score_weights, db=db)
        rule_type = str(data.get("ruleType") or "")
        try:
            wait_hours = max(0.0, float(data.get("waitForReplyHours") or 0))
        except (TypeError, ValueError):
            wait_hours = 0.0
        deadline_key = f"cond_deadline:{node_id}"
        entered_key = f"cond_entered:{node_id}"
        waiting_for_reply = (
            rule_type in REPLY_WAIT_RULES and wait_hours > 0 and enrollment.replied_at is None
        )

        if waiting_for_reply:
            deadline_raw = node_state.get(deadline_key)
            deadline = parse_iso_utc(deadline_raw) if deadline_raw else None
            if deadline is None:
                deadline = now_utc + timedelta(hours=wait_hours)
                node_state[deadline_key] = deadline.isoformat()
                node_state[entered_key] = now_utc.isoformat()
                enrollment.node_state_json = node_state
                enrollment.status = "waiting"
                enrollment.next_execute_at = deadline
                _log_step(
                    db,
                    automation_id=automation.id,
                    enrollment_id=enrollment.id,
                    node_id=node_id,
                    node_type=ntype,
                    outcome="waiting",
                    summary=f"Waiting up to {wait_hours:g}h for reply",
                    details={"deadline": deadline.isoformat()},
                    now_utc=now_utc,
                )
                return ("waiting_node", deadline, "", "waiting")
            entered_at = parse_iso_utc(node_state.get(entered_key))
            if entered_at is not None:
                ceiling = entered_at + timedelta(hours=wait_hours)
                if ceiling < deadline:
                    deadline = ceiling
            if now_utc < deadline:
                enrollment.status = "waiting"
                enrollment.next_execute_at = deadline
                return ("waiting_node", deadline, "", "waiting")

        node_state.pop(deadline_key, None)
        node_state.pop(entered_key, None)
        enrollment.node_state_json = node_state
        branch = "true" if matched else "false"
        nxt = next_node_id(outgoing_by_source, node_id, branch)
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome=f"branched_{branch}",
            summary=f"Condition '{rule_type}' evaluated to {branch.upper()}",
            details={"ruleType": rule_type, "branch": branch},
            now_utc=now_utc,
        )
        if not nxt:
            _complete_enrollment(
                db,
                automation,
                enrollment,
                node_id,
                ntype,
                f"Ended on {branch.upper()} branch",
                now_utc,
            )
            return ("terminal", None, branch, "completed")
        enrollment.status = "active"
        return ("moved", nxt, branch, "active")

    if ntype == "lead_score_op":
        res = apply_lead_score_op(
            result,
            data,
            node_id=node_id,
            score_weights=score_weights,
        )
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": res["outcome"],
            "newScore": res["newScore"],
            "newDelta": res["newDelta"],
        }
        enrollment.node_state_json = node_state
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome=res["outcome"],
            summary=res["summary"],
            details=res,
            now_utc=now_utc,
        )
        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db,
                automation,
                enrollment,
                node_id,
                ntype,
                "Completed after lead score operation",
                now_utc,
            )
            return ("terminal", None, "", "completed")
        enrollment.status = "active"
        enrollment.updated_at = now_utc
        return ("moved", nxt, "default", "active")

    if ntype == "send_whatsapp":
        fallback_mobile = data.get("fallbackMobile") is not False
        fallback_phone = data.get("fallbackPhone") is not False
        to_phone, phone_src = extract_whatsapp_phone(
            result, fallback_mobile=fallback_mobile, fallback_phone=fallback_phone
        )
        if not to_phone:
            summary = "Skipped WhatsApp: no valid phone / WhatsApp number on lead"
            node_state["last_node"] = {
                "id": node_id,
                "type": ntype,
                "outcome": "skipped",
                "summary": summary,
            }
            enrollment.node_state_json = node_state
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=node_id,
                node_type=ntype,
                outcome="skipped",
                summary=summary,
                now_utc=now_utc,
            )
        else:
            ctx = build_lead_context(result)
            msg_mode = str(data.get("messageMode") or "text").strip().lower()
            raw_body = str(data.get("bodyText") or "")
            rendered_body = render_template(raw_body, ctx)
            # Split template params BEFORE rendering tokens so commas inside a lead's
            # company name (e.g. "Acme, LLC") do not split one parameter into two.
            raw_params = data.get("templateParams")
            if isinstance(raw_params, list):
                param_templates = [str(p).strip() for p in raw_params if str(p).strip()]
            else:
                param_templates = [p.strip() for p in str(raw_params or "").split(",") if p.strip()]
            rendered_params = [render_template(p, ctx) for p in param_templates]
            wa_res = send_whatsapp_for_node(
                db,
                to_e164=to_phone,
                provider=str(data.get("provider") or "auto"),
                message_mode=msg_mode,
                body_text=rendered_body,
                template_name=str(data.get("templateName") or "") or None,
                template_lang=str(data.get("templateLang") or "en_US"),
                template_params=rendered_params,
                content_sid=str(data.get("contentSid") or "") or None,
            )
            outcome = (
                "sent"
                if wa_res.get("ok")
                else ("skipped" if wa_res.get("skipped") else "failed")
            )
            summary = (
                f"Sent WhatsApp to {to_phone} via {wa_res.get('provider')} ({phone_src})"
                if wa_res.get("ok")
                else f"WhatsApp {outcome}: {wa_res.get('error')}"
            )
            if not wa_res.get("skipped"):
                tpl_label = data.get("templateName") or data.get("contentSid") or ""
                tpl_body = (
                    f"[Template: {tpl_label}] {', '.join(rendered_params)}".strip()
                    if rendered_params
                    else f"[Template: {tpl_label}]"
                )
                db.add(
                    AutomationMessage(
                        automation_id=automation.id,
                        enrollment_id=enrollment.id,
                        node_id=node_id,
                        email_account_id=None,
                        direction="outbound",
                        channel="whatsapp",
                        provider=wa_res.get("provider"),
                        recipient_email=enrollment.recipient_email,
                        recipient_phone=to_phone,
                        sender_email=wa_res.get("provider") or "whatsapp",
                        subject=f"WhatsApp ({msg_mode})",
                        body_text=rendered_body if msg_mode == "text" else tpl_body,
                        provider_message_id=wa_res.get("provider_message_id"),
                        status="sent" if wa_res.get("ok") else "failed",
                        error=wa_res.get("error"),
                        sent_at=now_utc,
                    )
                )
            if not wa_res.get("ok") and not wa_res.get("skipped"):
                enrollment.last_error = str(wa_res.get("error") or "")[:500]
            node_state["last_node"] = {
                "id": node_id,
                "type": ntype,
                "outcome": outcome,
                "ok": bool(wa_res.get("ok")),
                "provider": wa_res.get("provider"),
                "recipientPhone": to_phone,
                "summary": summary,
            }
            enrollment.node_state_json = node_state
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=node_id,
                node_type=ntype,
                outcome=outcome,
                summary=summary,
                details={
                    "provider": wa_res.get("provider"),
                    "phone": to_phone,
                    "source": phone_src,
                },
                now_utc=now_utc,
            )

        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db, automation, enrollment, node_id, ntype, "Completed after WhatsApp", now_utc
            )
            return ("terminal", None, "", "completed")
        enrollment.status = "active"
        enrollment.updated_at = now_utc
        return ("moved", nxt, "default", "active")

    if ntype == "social_dm":
        ctx = build_lead_context(result)
        rendered_msg = render_template(str(data.get("messageText") or ""), ctx)
        rendered_title = render_template(
            str(data.get("taskTitle") or f"Social DM — {result.name or 'Lead'}"),
            ctx,
        )
        dm_res = execute_social_dm_node(
            db,
            automation=automation,
            enrollment_id=enrollment.id,
            node_id=node_id,
            result=result,
            data=data,
            rendered_message=rendered_msg,
            rendered_title=rendered_title,
        )
        if dm_res["outcome"] == "failed":
            enrollment.last_error = str(dm_res.get("summary") or "")[:500]
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": dm_res["outcome"],
            "ok": dm_res["outcome"] in {"sent", "task_created"},
            "summary": dm_res["summary"],
        }
        enrollment.node_state_json = node_state
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome=dm_res["outcome"],
            summary=dm_res["summary"],
            details=dm_res.get("details") or {},
            now_utc=now_utc,
        )
        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db, automation, enrollment, node_id, ntype, "Completed after Social DM", now_utc
            )
            return ("terminal", None, "", "completed")
        enrollment.status = "active"
        enrollment.updated_at = now_utc
        return ("moved", nxt, "default", "active")

    if ntype in SOCIAL_SCRAPER_NODE_TYPES:
        sc_res = execute_social_scraper_node(
            db,
            automation=automation,
            enrollment=enrollment,
            result=result,
            node_type=ntype,
            data=data,
            now_utc=now_utc,
        )
        outcome = sc_res["outcome"]
        summary = sc_res["summary"]
        retry_at = sc_res.get("retry_at")

        if outcome == "deferred":
            enrollment.status = "waiting"
            enrollment.current_node_id = node_id
            enrollment.next_execute_at = retry_at or (now_utc + timedelta(minutes=2))
            enrollment.updated_at = now_utc
            return ("waiting", node_id, "default", "waiting")

        if retry_at is not None and outcome in {"needs_reauth", "rate_limited"}:
            enrollment.last_error = str(sc_res.get("error") or summary)[:500]
            node_state["last_node"] = {
                "id": node_id,
                "type": ntype,
                "outcome": outcome,
                "ok": False,
                "summary": summary,
            }
            enrollment.node_state_json = node_state
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=node_id,
                node_type=ntype,
                outcome=outcome,
                summary=summary,
                details=sc_res.get("details") or {},
                now_utc=now_utc,
            )
            enrollment.status = "waiting"
            enrollment.current_node_id = node_id
            enrollment.next_execute_at = retry_at
            enrollment.updated_at = now_utc
            return ("waiting", node_id, "default", "waiting")

        if outcome in {"failed", "needs_reauth", "rate_limited"}:
            enrollment.last_error = str(sc_res.get("error") or summary)[:500]
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": outcome,
            "ok": outcome == "enriched",
            "summary": summary,
        }
        enrollment.node_state_json = node_state
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome=outcome,
            summary=summary,
            details=sc_res.get("details") or {},
            now_utc=now_utc,
        )
        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db,
                automation,
                enrollment,
                node_id,
                ntype,
                f"Completed after {summary}",
                now_utc,
            )
            return ("terminal", None, "", "completed")
        enrollment.status = "active"
        enrollment.updated_at = now_utc
        return ("moved", nxt, "default", "active")

    if ntype == "sheets_append":
        sh_res = execute_sheets_append_node(
            db,
            result=result,
            data=data,
            score_weights=score_weights,
        )
        if sh_res["outcome"] == "failed":
            enrollment.last_error = str(sh_res.get("summary") or "")[:500]
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": sh_res["outcome"],
            "ok": sh_res["outcome"] != "failed",
            "summary": sh_res["summary"],
        }
        enrollment.node_state_json = node_state
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome=sh_res["outcome"],
            summary=sh_res["summary"],
            details=sh_res.get("details") or {},
            now_utc=now_utc,
        )
        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db,
                automation,
                enrollment,
                node_id,
                ntype,
                "Completed after Sheets/Airtable append",
                now_utc,
            )
            return ("terminal", None, "", "completed")
        enrollment.status = "active"
        enrollment.updated_at = now_utc
        return ("moved", nxt, "default", "active")

    if ntype == "update_lead":
        changes: list[str] = []
        raw_status = str(data.get("setStatus") or "").strip().lower()
        if raw_status and raw_status in LEAD_STATUSES:
            if result.status != raw_status:
                result.status = raw_status
                changes.append(f"status={raw_status}")

        add_tags = normalize_tag_list(data.get("addTags"))
        remove_tags = normalize_tag_list(data.get("removeTags"))
        dropped_tags: list[str] = []
        if add_tags or remove_tags:
            new_csv, added, removed, dropped_tags = apply_lead_tag_updates(
                result.tags, add_tags, remove_tags
            )
            result.tags = new_csv
            if added:
                changes.append(f"+tags({', '.join(added)})")
            if removed:
                changes.append(f"-tags({', '.join(removed)})")
            if dropped_tags:
                changes.append(f"tag_cap_dropped({len(dropped_tags)})")

        raw_suppressed = data.get("setSuppressed")
        if isinstance(raw_suppressed, bool):
            if bool(result.suppressed) != raw_suppressed:
                result.suppressed = raw_suppressed
                changes.append(f"suppressed={raw_suppressed}")

        summary = (
            f"Updated lead: {', '.join(changes)}"
            if changes
            else "Updated lead: no changes needed"
        )
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": "updated_lead",
            "changes": changes,
        }
        enrollment.node_state_json = node_state
        details: dict[str, Any] = {"changes": changes}
        if dropped_tags:
            details["droppedForCap"] = dropped_tags
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome="updated_lead",
            summary=summary,
            details=details,
            now_utc=now_utc,
        )
        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db,
                automation,
                enrollment,
                node_id,
                ntype,
                "Completed after updating lead",
                now_utc,
            )
            return ("terminal", None, "", "completed")
        return ("moved", nxt, "default", "active")

    if ntype in {"send_gmail", "send_smtp"}:
        if not is_within_send_window(automation, now_utc):
            next_at = next_window_start(automation, now_utc)
            enrollment.status = "waiting"
            enrollment.next_execute_at = next_at
            return ("retry_in_batch", next_at, "", "waiting")

        recipient = extract_primary_email(result.email)
        if not recipient:
            enrollment.status = "failed"
            enrollment.last_error = "Lead has no valid email address"
            enrollment.completed_at = now_utc
            enrollment.next_execute_at = None
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=node_id,
                node_type=ntype,
                outcome="skipped",
                summary="Skipped: lead has no valid email address",
                now_utc=now_utc,
            )
            return ("terminal", None, "", "failed")

        if automation.verify_mx_before_send:
            domain = recipient.split("@", 1)[1]
            if not has_mx_record(domain):
                enrollment.status = "bounced"
                enrollment.bounced_at = now_utc
                enrollment.last_error = f"MX check failed: no mail server for '{domain}'"
                enrollment.completed_at = now_utc
                enrollment.next_execute_at = None
                _log_step(
                    db,
                    automation_id=automation.id,
                    enrollment_id=enrollment.id,
                    node_id=node_id,
                    node_type=ntype,
                    outcome="skipped",
                    summary=f"Skipped: domain '{domain}' has no MX records",
                    now_utc=now_utc,
                )
                return ("terminal", None, "", "bounced")

        account, retry_at, fatal_err = _select_sender_account(
            db, automation, enrollment, data, now_utc
        )
        if fatal_err:
            enrollment.status = "failed"
            enrollment.last_error = fatal_err
            enrollment.completed_at = now_utc
            enrollment.next_execute_at = None
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=node_id,
                node_type=ntype,
                outcome="failed",
                summary=fatal_err,
                now_utc=now_utc,
            )
            return ("terminal", None, "", "failed")
        if account is None:
            wake_at = retry_at or (now_utc + timedelta(minutes=5))
            enrollment.status = "waiting"
            enrollment.next_execute_at = wake_at
            return ("retry_in_batch", wake_at, "", "waiting")

        include_unsub = bool(
            data.get("includeUnsubscribeHeader") or automation.include_unsubscribe_footer
        )
        unsub_url = (
            build_unsubscribe_url(
                email=recipient,
                owner_id=str(automation.owner_id),
                enrollment_id=str(enrollment.id),
                result_id=str(result.id),
            )
            if include_unsub
            else None
        )

        ctx = build_lead_context(result, account)
        if unsub_url:
            ctx["unsubscribe_url"] = unsub_url
        subject = " ".join(
            render_template(str(data.get("subject") or ""), ctx).replace("\r", " ").splitlines()
        ).strip()
        body_text = render_template(str(data.get("bodyText") or ""), ctx)
        body_html_raw = str(data.get("bodyHtml") or "").strip()
        body_html = (
            render_template(body_html_raw, ctx, escape_html=True) if body_html_raw else None
        )
        if body_html and not body_text.strip():
            # Avoid sending an empty text/plain MIME part for HTML-only templates.
            stripped = re.sub(r"<br\s*/?>", "\n", body_html, flags=re.IGNORECASE)
            stripped = re.sub(r"</p\s*>", "\n\n", stripped, flags=re.IGNORECASE)
            stripped = re.sub(r"<[^>]+>", "", stripped)
            body_text = html.unescape(stripped).strip()

        if account.signature_text:
            body_text = f"{body_text}\n\n{account.signature_text}".strip()
        if body_html and account.signature_html:
            body_html = f"{body_html}<br/><br/>{account.signature_html}"

        if automation.include_unsubscribe_footer and unsub_url:
            safe_unsub_href = html.escape(unsub_url, quote=True)
            body_text = f"{body_text}\n\n---\nTo unsubscribe: {unsub_url}".strip()
            if body_html:
                body_html = (
                    f"{body_html}<br/><br/><small>Don't want these emails? "
                    f'<a href="{safe_unsub_href}">Unsubscribe</a></small>'
                )

        prior_msg = (
            _latest_outbound_message(db, enrollment.id)
            if data.get("replyInThread", False)
            else None
        )
        if prior_msg and not subject.lower().startswith("re:") and prior_msg.subject:
            subject = f"Re: {prior_msg.subject}"

        # Gmail API rejects threadIds that belong to a different mailbox (HTTP 404).
        same_account_thread_id = (
            prior_msg.provider_thread_id
            if prior_msg and prior_msg.email_account_id == account.id
            else None
        )
        unsubscribe_mailto = account.email_address if include_unsub else None
        outbound = OutboundEmail(
            to=recipient,
            from_email=account.email_address,
            from_name=account.sender_name,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
            in_reply_to=prior_msg.rfc_message_id if prior_msg else None,
            references=prior_msg.rfc_message_id if prior_msg else None,
            thread_id=same_account_thread_id,
            unsubscribe_mailto=unsubscribe_mailto,
            unsubscribe_url=unsub_url,
        )

        enrollment.recipient_email = recipient
        enrollment.attempts += 1
        try:
            send_res = send_for_account(db, account, outbound)
        except MailerError as exc:
            err_msg = str(exc)
            account.last_error = err_msg[:500]
            enrollment.last_error = err_msg[:500]
            node_state["last_node"] = {
                "id": node_id,
                "type": ntype,
                "outcome": "failed",
                "ok": False,
                "summary": err_msg[:200],
            }
            enrollment.node_state_json = node_state
            send_marketing_alert(
                db,
                "account_error",
                f"Email send failed on {account.email_address}: {err_msg[:140]}",
                {"accountId": str(account.id), "automationId": str(automation.id)},
            )
            db.add(
                AutomationMessage(
                    automation_id=automation.id,
                    enrollment_id=enrollment.id,
                    node_id=node_id,
                    email_account_id=account.id,
                    direction="outbound",
                    recipient_email=recipient,
                    sender_email=account.email_address,
                    subject=subject[:500],
                    body_text=body_text,
                    body_html=body_html,
                    status="failed",
                    variant=enrollment.variant,
                    error=err_msg[:500],
                    sent_at=now_utc,
                )
            )
            _log_step(
                db,
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=node_id,
                node_type=ntype,
                outcome="failed",
                summary=f"Send failed (attempt {enrollment.attempts}): {err_msg}",
                now_utc=now_utc,
            )
            if enrollment.attempts >= 3:
                enrollment.status = "failed"
                enrollment.completed_at = now_utc
                enrollment.next_execute_at = None
                return ("terminal", None, "", "failed")
            retry_at = now_utc + timedelta(minutes=10 * enrollment.attempts)
            enrollment.status = "waiting"
            enrollment.next_execute_at = retry_at
            return ("retry_in_batch", retry_at, "", "waiting")

        # Success — atomic SQL increment (resetting on day rollover) avoids lost updates
        today = now_utc.date()
        db.execute(
            update(EmailAccount)
            .where(EmailAccount.id == account.id)
            .values(
                sent_today_date=today,
                sent_today_count=case(
                    (
                        EmailAccount.sent_today_date == today,
                        func.coalesce(EmailAccount.sent_today_count, 0) + 1,
                    ),
                    else_=1,
                ),
                last_sent_at=now_utc,
                last_error=None,
            )
        )
        account.sent_today_date = today
        account.sent_today_count = (
            db.scalar(select(EmailAccount.sent_today_count).where(EmailAccount.id == account.id))
            or 0
        )
        account.last_sent_at = now_utc
        account.last_error = None
        enrollment.attempts = 0
        enrollment.last_error = None
        enrollment.last_account_id = account.id
        node_state["last_node"] = {
            "id": node_id,
            "type": ntype,
            "outcome": "sent",
            "ok": True,
        }
        enrollment.node_state_json = node_state

        db.add(
            AutomationMessage(
                automation_id=automation.id,
                enrollment_id=enrollment.id,
                node_id=node_id,
                email_account_id=account.id,
                direction="outbound",
                recipient_email=recipient,
                sender_email=account.email_address,
                subject=subject[:500],
                body_text=body_text,
                body_html=body_html,
                rfc_message_id=send_res.rfc_message_id,
                in_reply_to=outbound.in_reply_to,
                provider_message_id=send_res.provider_message_id,
                provider_thread_id=send_res.provider_thread_id,
                status="sent",
                variant=enrollment.variant,
                sent_at=now_utc,
            )
        )
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=node_id,
            node_type=ntype,
            outcome="sent",
            summary=f"Sent '{subject[:70]}' to {recipient} via {account.email_address}",
            details={
                "accountId": str(account.id),
                "to": recipient,
                "subject": subject,
                "variant": enrollment.variant,
            },
            now_utc=now_utc,
        )

        nxt = next_node_id(outgoing_by_source, node_id)
        if not nxt:
            _complete_enrollment(
                db,
                automation,
                enrollment,
                node_id,
                ntype,
                "Completed after sending email",
                now_utc,
            )
            return ("terminal", None, "", "completed")
        enrollment.status = "active"
        enrollment.updated_at = now_utc
        return ("moved", nxt, "default", "sent")

    enrollment.status = "failed"
    enrollment.last_error = f"Unsupported node type: {ntype}"
    enrollment.completed_at = now_utc
    enrollment.next_execute_at = None
    return ("terminal", None, "", "failed")


def advance_enrollment(
    db: Session,
    automation: Automation,
    enrollment: AutomationEnrollment,
    now_utc: datetime,
    *,
    nodes_by_id: dict[str, dict[str, Any]] | None = None,
    outgoing_by_source: dict[str, list[dict]] | None = None,
    suppression_entries: list[tuple[str, str]] | None = None,
    score_weights: dict[str, Any] | None = None,
) -> str:
    if enrollment.status in ENROLLMENT_TERMINAL_STATUSES:
        return enrollment.status

    if nodes_by_id is None or outgoing_by_source is None:
        nodes_by_id, outgoing_by_source = index_graph(automation.graph_json or {})
    if suppression_entries is None and automation.respect_suppression:
        suppression_entries = _load_suppression_entries(db)
    elif suppression_entries is None:
        suppression_entries = []
    if score_weights is None:
        score_weights = get_score_weights(db)

    result = db.get(Result, enrollment.result_id)
    if result is None:
        enrollment.status = "failed"
        enrollment.last_error = "Lead record no longer exists"
        enrollment.completed_at = now_utc
        enrollment.next_execute_at = None
        db.commit()
        return "failed"

    if _is_suppressed_lead(automation, result, suppression_entries):
        enrollment.status = "suppressed"
        enrollment.completed_at = now_utc
        enrollment.next_execute_at = None
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=enrollment.current_node_id or "start",
            node_type="guard",
            outcome="suppressed",
            summary="Stopped because lead is now suppressed",
            now_utc=now_utc,
        )
        db.commit()
        return "suppressed"

    for _hop in range(_MAX_HOPS_PER_TICK):
        curr_id = enrollment.current_node_id
        if not curr_id or curr_id not in nodes_by_id:
            _complete_enrollment(
                db, automation, enrollment, curr_id or "end", "stop", "Reached end", now_utc
            )
            db.commit()
            return "completed"

        node = nodes_by_id[curr_id]
        kind, payload, _handle, label = _execute_single_node_step(
            db,
            automation=automation,
            enrollment=enrollment,
            result=result,
            node_id=curr_id,
            node=node,
            outgoing_by_source=outgoing_by_source,
            score_weights=score_weights,
            now_utc=now_utc,
        )

        if kind in {"terminal", "waiting_node", "retry_in_batch"}:
            db.commit()
            return label

        # kind == "moved"
        nxt = str(payload)
        nxt_node = nodes_by_id.get(nxt)
        if label == "sent":
            if nxt_node and nxt_node.get("type") == "stop":
                stop_label = (
                    str((nxt_node.get("data") or {}).get("label") or "").strip()
                    or "Completed sequence"
                )
                _complete_enrollment(db, automation, enrollment, nxt, "stop", stop_label, now_utc)
                db.commit()
                return "completed"
            enrollment.current_node_id = nxt
            enrollment.next_execute_at = now_utc
            enrollment.updated_at = now_utc
            db.commit()
            return "sent"

        enrollment.current_node_id = nxt
        enrollment.next_execute_at = now_utc
        enrollment.updated_at = now_utc
        continue

    enrollment.status = "failed"
    enrollment.last_error = "Exceeded maximum step hops per execution tick"
    enrollment.completed_at = now_utc
    enrollment.next_execute_at = None
    db.commit()
    return "failed"


def _place_in_outbox(
    db: Session,
    automation_id: uuid.UUID,
    enrollment: AutomationEnrollment,
    *,
    parent_node_id: str,
    target_node_id: str,
    source_handle: str,
    batch_id: str,
    batch_seq: int,
    item_index: int,
    child_ready_at: datetime | None,
    now_utc: datetime,
) -> None:
    """Set a parent-processed item aside in the indexed FIFO outbox for `target_node_id`."""
    wake_at = child_ready_at if child_ready_at and child_ready_at > now_utc else now_utc
    enrollment.current_node_id = target_node_id
    enrollment.status = "waiting"
    enrollment.next_execute_at = wake_at
    enrollment.updated_at = now_utc
    upsert_queue_row(
        db,
        automation_id=automation_id,
        enrollment=enrollment,
        state="outbox",
        target_node_id=target_node_id,
        parent_node_id=parent_node_id,
        source_handle=source_handle or "default",
        batch_id=batch_id,
        batch_seq=batch_seq,
        item_index=item_index,
        next_execute_at=wake_at,
        accepted_at=None,
        enqueued_at=now_utc,
        now_utc=now_utc,
    )


def _prepare_enrollment_for_step(
    db: Session,
    *,
    automation: Automation,
    enrollment: AutomationEnrollment,
    suppression_entries: list[tuple[str, str]],
    now_utc: datetime,
) -> Result | str:
    """Load `Result` and check suppression guard. Returns `Result` or terminal status string."""
    result = db.get(Result, enrollment.result_id)
    if result is None:
        enrollment.status = "failed"
        enrollment.last_error = "Lead record no longer exists"
        enrollment.completed_at = now_utc
        enrollment.next_execute_at = None
        delete_queue_row(db, enrollment)
        return "failed"

    if _is_suppressed_lead(automation, result, suppression_entries):
        enrollment.status = "suppressed"
        enrollment.completed_at = now_utc
        enrollment.next_execute_at = None
        delete_queue_row(db, enrollment)
        _log_step(
            db,
            automation_id=automation.id,
            enrollment_id=enrollment.id,
            node_id=enrollment.current_node_id or "start",
            node_type="guard",
            outcome="suppressed",
            summary="Stopped because lead is now suppressed",
            now_utc=now_utc,
        )
        return "suppressed"

    return result


def _persist_runtime_merge(db: Session, automation: Automation, runtime: dict[str, Any]) -> None:
    """Persist runtime changes without clobbering concurrent external `paused` toggles."""
    fresh_raw = db.scalar(
        select(Automation.node_runtime_json).where(Automation.id == automation.id)
    )
    merged = clone_runtime_dict(fresh_raw if isinstance(fresh_raw, dict) else {})
    for nid, entry in runtime.items():
        if not isinstance(entry, dict):
            continue
        cur = merged.get(nid)
        if isinstance(cur, dict) and "paused" in cur:
            updated = dict(entry)
            updated["paused"] = cur["paused"]
            merged[nid] = updated
        else:
            merged[nid] = dict(entry)
    automation.node_runtime_json = merged


def run_automation_batch(
    db: Session,
    automation: Automation,
    *,
    limit: int = 50,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Execute one tick using indexed FIFO queues, fair scheduling, jittered cooldowns,
    backpressure caps (`maxOutboxBatches` / `strict_wait`), and partial-batch timeouts.
    """
    now = now_utc or utc_now()
    locked = db.execute(
        select(Automation).where(Automation.id == automation.id).with_for_update()
    ).scalar_one_or_none()
    if locked is not None:
        automation = locked
    if automation.status != "active":
        return {"processed": 0, "enrolled": 0, "batchesCompleted": 0, "status": automation.status}

    enrolled = 0
    if automation.auto_enroll_new_leads:
        enrolled = sync_enrollments(db, automation, now_utc=now)
    enrolled += sync_schedule_triggers(db, automation, now_utc=now)

    nodes_by_id, outgoing = index_graph(automation.graph_json or {})
    suppression_entries = _load_suppression_entries(db) if automation.respect_suppression else []
    score_weights = get_score_weights(db)
    ordered_node_ids = topological_node_order(nodes_by_id, outgoing)
    start_ids = [
        nid for nid in ordered_node_ids if nodes_by_id[nid].get("type") in ENTRY_NODE_TYPES
    ]
    start_id_set = set(start_ids)
    start_target_by_id: dict[str, str | None] = {
        sid: next_node_id(outgoing, sid) for sid in start_ids
    }
    worker_node_ids = [nid for nid in ordered_node_ids if nid not in start_id_set]
    downstream_first = list(reversed(worker_node_ids))
    runtime = clone_runtime(automation)

    # Ensure every running enrollment (including legacy rows) has an indexed queue row
    backfill_missing_queue_rows(db, automation, nodes_by_id, now)

    outcomes: dict[str, int] = {}
    total_processed = 0
    batches_completed = 0
    timed_out_total = 0
    max_cycles = 25

    def _record(label: str) -> None:
        outcomes[label] = outcomes.get(label, 0) + 1

    def _node_cfg(node_id: str):
        node = nodes_by_id.get(node_id) or {}
        return get_node_batch_settings(
            node.get("data"), node_type=str(node.get("type") or "")
        )

    def _child_ready_at(child_id: str) -> datetime | None:
        if child_id not in nodes_by_id:
            return None
        cfg = _node_cfg(child_id)
        c_rt = get_node_runtime(runtime, child_id)
        return effective_cooldown_until(c_rt, cfg.delay_delta, jitter_max_s=cfg.jitter_max_s)

    def _cleanup_orphan_queue_rows() -> None:
        rows = db.execute(
            select(AutomationNodeQueue, AutomationEnrollment)
            .join(
                AutomationEnrollment,
                AutomationEnrollment.id == AutomationNodeQueue.enrollment_id,
            )
            .where(AutomationNodeQueue.automation_id == automation.id)
            .limit(500)
        ).all()
        for q_row, enr in rows:
            if enr.status not in ENROLLMENT_RUNNING_STATUSES:
                db.delete(q_row)
            elif not q_row.target_node_id or q_row.target_node_id not in nodes_by_id:
                _complete_enrollment(
                    db,
                    automation,
                    enr,
                    q_row.target_node_id or "end",
                    "stop",
                    "Reached end",
                    now,
                )
                delete_queue_row(db, enr)
                _record("completed")

    def _fetch_node_rows(
        node_id: str, states: tuple[str, ...], *, max_rows: int = 200
    ) -> list[tuple[AutomationNodeQueue, AutomationEnrollment]]:
        return list(
            db.execute(
                select(AutomationNodeQueue, AutomationEnrollment)
                .join(
                    AutomationEnrollment,
                    AutomationEnrollment.id == AutomationNodeQueue.enrollment_id,
                )
                .where(
                    AutomationNodeQueue.automation_id == automation.id,
                    AutomationNodeQueue.target_node_id == node_id,
                    AutomationNodeQueue.state.in_(states),
                    AutomationEnrollment.status.in_(tuple(ENROLLMENT_RUNNING_STATUSES)),
                )
                .order_by(
                    AutomationNodeQueue.batch_seq.asc(),
                    AutomationNodeQueue.enqueued_at.asc(),
                    AutomationNodeQueue.item_index.asc(),
                    AutomationEnrollment.enrolled_at.asc(),
                    AutomationEnrollment.id.asc(),
                )
                .limit(max_rows)
            ).all()
        )

    def _fetch_pullable_rows(
        node_id: str, *, max_rows: int = 200
    ) -> list[tuple[AutomationNodeQueue, AutomationEnrollment]]:
        """Return queued items ready for `node_id` in strict FIFO order.

        Prioritizes items already waiting at `node_id` (own inbox / upstream outbox),
        followed by unpulled leads waiting in any connected, unpaused `start` pool.
        """
        rows = _fetch_node_rows(node_id, ("inbox", "outbox"), max_rows=max_rows)
        for sid in start_ids:
            remaining = max_rows - len(rows)
            if remaining <= 0:
                break
            if start_target_by_id.get(sid) != node_id:
                continue
            if get_node_runtime(runtime, sid).get("paused"):
                continue
            rows.extend(_fetch_node_rows(sid, ("inbox",), max_rows=remaining))
        return rows

    def _run_batch_item(
        enr: AutomationEnrollment,
        *,
        node_id: str,
        node: dict[str, Any],
        batch_id: str,
        batch_seq: int,
        item_index: int,
        accepted_at: datetime | None = None,
    ) -> tuple[bool, str]:
        """Run one enrollment inside `node_id`. Returns `(still_in_batch, label)`."""
        nonlocal total_processed
        total_processed += 1

        checked = _prepare_enrollment_for_step(
            db,
            automation=automation,
            enrollment=enr,
            suppression_entries=suppression_entries,
            now_utc=now,
        )
        if isinstance(checked, str):
            _record(checked)
            return False, checked

        kind, payload, handle, label = _execute_single_node_step(
            db,
            automation=automation,
            enrollment=enr,
            result=checked,
            node_id=node_id,
            node=node,
            outgoing_by_source=outgoing,
            score_weights=score_weights,
            now_utc=now,
        )

        if kind == "terminal":
            delete_queue_row(db, enr)
            _record(label)
            return False, label

        if kind == "waiting_node":
            upsert_queue_row(
                db,
                automation_id=automation.id,
                enrollment=enr,
                state="waiting_node",
                target_node_id=node_id,
                batch_id=batch_id,
                batch_seq=batch_seq,
                item_index=item_index,
                next_execute_at=payload if isinstance(payload, datetime) else enr.next_execute_at,
                accepted_at=None,
                enqueued_at=now,
                now_utc=now,
            )
            _record("waiting")
            return False, "waiting"

        if kind == "retry_in_batch":
            upsert_queue_row(
                db,
                automation_id=automation.id,
                enrollment=enr,
                state="in_batch",
                target_node_id=node_id,
                batch_id=batch_id,
                batch_seq=batch_seq,
                item_index=item_index,
                next_execute_at=payload if isinstance(payload, datetime) else enr.next_execute_at,
                accepted_at=accepted_at or now,
                enqueued_at=now,
                now_utc=now,
            )
            _record("waiting")
            return True, "waiting"

        target_id = str(payload)
        _place_in_outbox(
            db,
            automation.id,
            enr,
            parent_node_id=node_id,
            target_node_id=target_id,
            source_handle=handle,
            batch_id=batch_id,
            batch_seq=batch_seq,
            item_index=item_index,
            child_ready_at=_child_ready_at(target_id),
            now_utc=now,
        )
        _record(label)
        return False, label

    for _cycle in range(max_cycles):
        if automation.status != "active" or total_processed >= limit:
            break

        made_progress = False
        _cleanup_orphan_queue_rows()

        # Keep Start node runtime clean (pure pool: never processing or cooling down).
        # If Start has no outgoing edge and isn't paused, complete its pooled leads.
        for sid in start_ids:
            s_rt = get_node_runtime(runtime, sid)
            s_rt["activeBatchId"] = None
            s_rt["activeBatchSeq"] = None
            s_rt["activeBatchSize"] = 0
            s_rt["cooldownUntil"] = None
            if s_rt.get("paused"):
                s_rt["status"] = "paused"
                continue
            s_rt["status"] = "idle"
            if start_target_by_id.get(sid) is None:
                pooled = _fetch_node_rows(sid, ("inbox",))
                for _q, enr in pooled:
                    if total_processed >= limit:
                        break
                    total_processed += 1
                    made_progress = True
                    _complete_enrollment(
                        db,
                        automation,
                        enr,
                        sid,
                        "start",
                        "No steps after Start",
                        now,
                    )
                    delete_queue_row(db, enr)
                    _record("completed")
                if pooled:
                    automation.node_runtime_json = clone_runtime_dict(runtime)
                    db.commit()

        # Pass A (downstream-first): flush expired timers & resume active batches so
        # downstream drains BEFORE upstream queues more work.
        for node_id in downstream_first:
            if automation.status != "active" or total_processed >= limit:
                break
            node = nodes_by_id[node_id]
            cfg = _node_cfg(node_id)
            rt = get_node_runtime(runtime, node_id)
            if rt.get("paused"):
                rt["status"] = "paused"
                continue

            # 1) Flush expired item-level timers (`delay` / `condition` reply wait)
            due_waiting: list[tuple[AutomationNodeQueue, AutomationEnrollment]] = []
            for q_row, enr in _fetch_node_rows(node_id, ("waiting_node",)):
                due_at = q_row.next_execute_at or enr.next_execute_at
                is_due = due_at is not None and due_at <= now
                if not is_due and node.get("type") == "delay":
                    n_data = node.get("data") or {}
                    if not n_data.get("waitForSendWindow"):
                        ns = enr.node_state_json or {}
                        entered_at = parse_iso_utc(ns.get(f"delay_entered:{node_id}"))
                        if entered_at is not None and entered_at + _max_delay_delta(n_data) <= now:
                            is_due = True
                elif not is_due and node.get("type") == "condition":
                    if enr.replied_at is not None:
                        is_due = True
                    else:
                        n_data = node.get("data") or {}
                        try:
                            wh = max(0.0, float(n_data.get("waitForReplyHours") or 0))
                        except (TypeError, ValueError):
                            wh = 0.0
                        ns = enr.node_state_json or {}
                        entered_at = parse_iso_utc(ns.get(f"cond_entered:{node_id}"))
                        if entered_at is not None and entered_at + timedelta(hours=wh) <= now:
                            is_due = True
                if is_due:
                    due_waiting.append((q_row, enr))
            if due_waiting:
                flush_batch_id = new_batch_id()
                flush_seq = allocate_batch_seq(runtime)
                for idx, (_q, enr) in enumerate(due_waiting):
                    if total_processed >= limit:
                        break
                    made_progress = True
                    _run_batch_item(
                        enr,
                        node_id=node_id,
                        node=node,
                        batch_id=flush_batch_id,
                        batch_seq=flush_seq,
                        item_index=idx,
                    )
                automation.node_runtime_json = clone_runtime_dict(runtime)
                db.commit()

            # 2) Resume active batch items (and quarantine items past batchItemTimeoutMinutes)
            in_batch_pairs = _fetch_node_rows(node_id, ("in_batch",))
            if in_batch_pairs:
                still_active = 0
                timed_out_here = 0
                processed_here = 0
                for q, enr in in_batch_pairs:
                    acc_at = q.accepted_at or parse_iso_utc(
                        (enr.node_state_json or {}).get("_queue", {}).get("acceptedAt")
                    ) or q.enqueued_at or now
                    # Check partial-batch timeout
                    if cfg.item_timeout_minutes > 0 and now >= acc_at + timedelta(
                        minutes=cfg.item_timeout_minutes
                    ):
                        enr.status = "failed"
                        enr.last_error = (
                            f"Timed out waiting in batch after {cfg.item_timeout_minutes:g}m"
                        )
                        enr.completed_at = now
                        enr.next_execute_at = None
                        enr.updated_at = now
                        _log_step(
                            db,
                            automation_id=automation.id,
                            enrollment_id=enr.id,
                            node_id=node_id,
                            node_type=str(node.get("type") or ""),
                            outcome="batch_timeout",
                            summary=enr.last_error,
                            now_utc=now,
                        )
                        delete_queue_row(db, enr)
                        _record("failed")
                        timed_out_here += 1
                        timed_out_total += 1
                        total_processed += 1
                        made_progress = True
                        continue

                    due_at = q.next_execute_at or enr.next_execute_at
                    if due_at is not None and due_at > now:
                        still_active += 1
                        continue
                    if total_processed >= limit:
                        still_active += 1
                        continue

                    b_id = str(q.batch_id or rt.get("activeBatchId") or new_batch_id())
                    b_seq = int(
                        q.batch_seq
                        or rt.get("activeBatchSeq")
                        or allocate_batch_seq(runtime)
                    )
                    made_progress = True
                    processed_here += 1
                    stays, _ = _run_batch_item(
                        enr,
                        node_id=node_id,
                        node=node,
                        batch_id=b_id,
                        batch_seq=b_seq,
                        item_index=q.item_index,
                        accepted_at=acc_at,
                    )
                    if stays:
                        still_active += 1

                if still_active == 0 and rt.get("activeBatchId"):
                    mark_node_batch_completed(
                        rt,
                        delay_delta=cfg.delay_delta,
                        processed_count=int(rt.get("activeBatchSize") or processed_here),
                        now_utc=now,
                        jitter_min_s=cfg.jitter_min_s,
                        jitter_max_s=cfg.jitter_max_s,
                        timed_out_count=timed_out_here,
                    )
                    batches_completed += 1
                automation.node_runtime_json = clone_runtime_dict(runtime)
                db.commit()
            elif rt.get("activeBatchId"):
                mark_node_batch_completed(
                    rt,
                    delay_delta=cfg.delay_delta,
                    processed_count=int(rt.get("activeBatchSize") or 0),
                    now_utc=now,
                    jitter_min_s=cfg.jitter_min_s,
                    jitter_max_s=cfg.jitter_max_s,
                )
                batches_completed += 1
                automation.node_runtime_json = clone_runtime_dict(runtime)
                db.commit()

        # Pass B (fair scheduling across ready worker nodes): compute outbox counts once per cycle
        outbox_map = fetch_outbox_batches_by_target(db, automation.id)
        ready_nodes_with_work: list[str] = []
        for node_id in worker_node_ids:
            node = nodes_by_id[node_id]
            cfg = _node_cfg(node_id)
            rt = get_node_runtime(runtime, node_id)
            in_batch_cnt = len(_fetch_node_rows(node_id, ("in_batch",)))
            accepting, ready_at, block_reason = is_node_accepting(
                rt,
                cfg.delay_delta,
                now,
                in_batch_count=in_batch_cnt,
                jitter_max_s=cfg.jitter_max_s,
                backpressure_mode=cfg.backpressure_mode,
                max_outbox_batches=cfg.max_outbox_batches,
                outbox_batches_by_target=outbox_map.get(node_id),
            )
            if not accepting:
                if block_reason == "paused":
                    rt["status"] = "paused"
                elif block_reason == "cooldown" and ready_at is not None:
                    rt["status"] = "cooldown"
                    rt["cooldownUntil"] = ready_at.isoformat()
                elif block_reason in {"backpressure_strict", "backpressure_cap"}:
                    rt["status"] = "blocked"
                continue
            rt["status"] = "idle"
            if _fetch_pullable_rows(node_id):
                ready_nodes_with_work.append(node_id)

        if not ready_nodes_with_work:
            if not made_progress:
                break
            continue

        remaining_total = max(0, limit - total_processed)
        if remaining_total <= 0:
            break

        # Fair per-node share across ready nodes so upstream never starves downstream
        fair_cap = (
            max(1, remaining_total // len(ready_nodes_with_work))
            if len(ready_nodes_with_work) > 1
            else remaining_total
        )

        for node_id in ready_nodes_with_work:
            if automation.status != "active" or total_processed >= limit:
                break

            node = nodes_by_id[node_id]
            cfg = _node_cfg(node_id)
            rt = get_node_runtime(runtime, node_id)
            outbox_map = fetch_outbox_batches_by_target(db, automation.id)
            in_batch_cnt = len(_fetch_node_rows(node_id, ("in_batch",)))
            accepting, _ready_at, _reason = is_node_accepting(
                rt,
                cfg.delay_delta,
                now,
                in_batch_count=in_batch_cnt,
                jitter_max_s=cfg.jitter_max_s,
                backpressure_mode=cfg.backpressure_mode,
                max_outbox_batches=cfg.max_outbox_batches,
                outbox_batches_by_target=outbox_map.get(node_id),
            )
            if not accepting:
                continue

            ready_pairs = _fetch_pullable_rows(node_id)
            if not ready_pairs:
                continue

            remaining_budget = max(1, limit - total_processed)
            node_budget = min(cfg.batch_size, remaining_budget)
            # Apply fair cap only when we have multiple competing nodes and budget allows batching
            if (
                len(ready_nodes_with_work) > 1
                and total_processed > 0
                and remaining_budget < min(cfg.batch_size, len(ready_pairs))
            ):
                continue
            if node_budget > fair_cap and len(ready_nodes_with_work) > 1 and total_processed == 0:
                # Let a single batch still proceed intact if it fits in total limit
                node_budget = min(cfg.batch_size, remaining_budget)

            admitted_pairs = ready_pairs[:node_budget]
            if not admitted_pairs:
                continue

            batch_id = new_batch_id()
            batch_seq = allocate_batch_seq(runtime)
            mark_node_batch_started(
                rt,
                batch_id=batch_id,
                batch_seq=batch_seq,
                batch_size=len(admitted_pairs),
            )
            made_progress = True

            for idx, (q_item, enr) in enumerate(admitted_pairs):
                if q_item.target_node_id in start_id_set:
                    enr.status = "active"
                    enr.current_node_id = node_id
                    enr.updated_at = now
                upsert_queue_row(
                    db,
                    automation_id=automation.id,
                    enrollment=enr,
                    state="in_batch",
                    target_node_id=node_id,
                    batch_id=batch_id,
                    batch_seq=batch_seq,
                    item_index=idx,
                    next_execute_at=now,
                    accepted_at=now,
                    enqueued_at=now,
                    now_utc=now,
                )
            automation.node_runtime_json = clone_runtime_dict(runtime)
            db.flush()

            still_in_batch = 0
            for idx, (_q, enr) in enumerate(admitted_pairs):
                if automation.status != "active":
                    still_in_batch += 1
                    continue
                stays, _ = _run_batch_item(
                    enr,
                    node_id=node_id,
                    node=node,
                    batch_id=batch_id,
                    batch_seq=batch_seq,
                    item_index=idx,
                    accepted_at=now,
                )
                if stays:
                    still_in_batch += 1

            if still_in_batch == 0:
                mark_node_batch_completed(
                    rt,
                    delay_delta=cfg.delay_delta,
                    processed_count=len(admitted_pairs),
                    now_utc=now,
                    jitter_min_s=cfg.jitter_min_s,
                    jitter_max_s=cfg.jitter_max_s,
                )
                batches_completed += 1

            automation.node_runtime_json = clone_runtime_dict(runtime)
            db.commit()

        if not made_progress:
            break

    # Compute earliest wake-up across cooling nodes with queued items, timeouts, & waiting rows
    next_wake_at: datetime | None = None
    remaining_q_rows = (
        db.execute(
            select(AutomationNodeQueue)
            .where(AutomationNodeQueue.automation_id == automation.id)
            .limit(1000)
        )
        .scalars()
        .all()
    )
    nodes_with_inbox: set[str] = set()
    for q_row in remaining_q_rows:
        if q_row.state in {"inbox", "outbox"}:
            if q_row.target_node_id in start_id_set:
                s_rt = get_node_runtime(runtime, q_row.target_node_id)
                tgt = start_target_by_id.get(q_row.target_node_id)
                if tgt and not s_rt.get("paused"):
                    nodes_with_inbox.add(tgt)
            else:
                nodes_with_inbox.add(q_row.target_node_id)
        if q_row.next_execute_at is not None and q_row.next_execute_at > now:
            if next_wake_at is None or q_row.next_execute_at < next_wake_at:
                next_wake_at = q_row.next_execute_at
        if q_row.state == "in_batch" and q_row.accepted_at is not None:
            cfg = _node_cfg(q_row.target_node_id)
            if cfg.item_timeout_minutes > 0:
                to_at = q_row.accepted_at + timedelta(minutes=cfg.item_timeout_minutes)
                if to_at > now and (next_wake_at is None or to_at < next_wake_at):
                    next_wake_at = to_at

    for nid in nodes_with_inbox:
        if nid not in nodes_by_id:
            continue
        cfg = _node_cfg(nid)
        rt = get_node_runtime(runtime, nid)
        if rt.get("paused"):
            continue
        cd_until = effective_cooldown_until(rt, cfg.delay_delta, jitter_max_s=cfg.jitter_max_s)
        if cd_until is not None and cd_until > now:
            if next_wake_at is None or cd_until < next_wake_at:
                next_wake_at = cd_until

    _persist_runtime_merge(db, automation, runtime)
    db.commit()

    if not automation.auto_enroll_new_leads:
        remaining = (
            db.scalar(
                select(func.count())
                .select_from(AutomationEnrollment)
                .where(
                    AutomationEnrollment.automation_id == automation.id,
                    AutomationEnrollment.status.in_(tuple(ENROLLMENT_RUNNING_STATUSES)),
                )
            )
            or 0
        )
        if remaining == 0:
            automation.status = "completed"
            db.commit()

    return {
        "enrolled": enrolled,
        "processed": total_processed,
        "batchesCompleted": batches_completed,
        "timedOut": timed_out_total,
        "outcomes": outcomes,
        "nextWakeAt": next_wake_at.isoformat() if next_wake_at else None,
        "status": automation.status,
    }


def clone_runtime_dict(runtime: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(runtime))
