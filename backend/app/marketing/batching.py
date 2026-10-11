"""Per-node batching, post-batch cooldown (with jitter), backpressure, and indexed FIFO outbox.

The `start` entry node is a pure Lead Set pool (no batch size, delay, jitter,
outbox cap, or item timeout). Every downstream worker node pulls from `start`
(or from its upstream node's FIFO outbox) according to its own batch contract:
1. Accepts at most one batch (up to `batchSize` items) at a time.
2. Processes that batch completely (with optional `batchItemTimeoutMinutes` to
   quarantine stuck items) before entering its post-batch cooldown
   (`batchDelayAmount` + `batchDelayUnit`, plus optional random jitter in seconds).
3. While cooling down, paused, or processing an active batch, the node does NOT
   accept a new batch from upstream.
4. Backpressure mode:
   - `"outbox"` (default): parent sets finished batches aside in its FIFO outbox
     (tagged with a monotonic `batchSeq`) and continues pulling the next batch
     unless `maxOutboxBatches` is reached on any outgoing branch.
   - `"strict_wait"`: parent waits until its previous outgoing outbox drains
     completely before accepting a new batch from upstream.
5. Once a child opens up, it pulls the oldest (firstly done) items/batches first
   from the indexed `automation_node_queue` table (strict FIFO order).
"""

from __future__ import annotations

import copy
import random
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db.models.marketing import (
    ENROLLMENT_RUNNING_STATUSES,
    Automation,
    AutomationEnrollment,
    AutomationNodeQueue,
)
from app.db.models.result import Result
from app.marketing.time_utils import utc_now

BATCH_DELAY_UNITS = ("seconds", "minutes", "hours", "days")
BACKPRESSURE_MODES = ("outbox", "strict_wait")
DEFAULT_BATCH_SIZE = 10
DEFAULT_BATCH_DELAY_AMOUNT = 0.0
DEFAULT_BATCH_DELAY_UNIT = "seconds"
MAX_BATCH_SIZE = 10_000
MAX_OUTBOX_BATCHES = 10_000

_UNIT_SECONDS: dict[str, float] = {
    "seconds": 1.0,
    "minutes": 60.0,
    "hours": 3600.0,
    "days": 86400.0,
}

# Smart per-node defaults used whenever a node does not override batch fields explicitly.
# `start` is intentionally excluded — it is a pure Lead Set pool, never batched.
DEFAULT_BATCH_BY_NODE_TYPE: dict[str, tuple[int, float, str]] = {
    "stop": (50, 0.0, "seconds"),
    "send_gmail": (5, 60.0, "seconds"),
    "send_smtp": (5, 60.0, "seconds"),
    "send_whatsapp": (5, 30.0, "seconds"),
    "social_dm": (5, 20.0, "seconds"),
    "sheets_append": (10, 5.0, "seconds"),
    "lead_score_op": (25, 0.0, "seconds"),
    "deep_crawl": (3, 15.0, "seconds"),
    "facebook_scraper": (1, 90.0, "seconds"),
    "instagram_scraper": (1, 90.0, "seconds"),
    "linkedin_scraper": (1, 90.0, "seconds"),
    "find_website": (5, 10.0, "seconds"),
    "registry_lookup": (5, 10.0, "seconds"),
    "xray_lookup": (5, 10.0, "seconds"),
    "pattern_verify": (5, 10.0, "seconds"),
    "waterfall_enrich": (5, 10.0, "seconds"),
    "site_audit": (5, 10.0, "seconds"),
    "tech_fingerprint": (5, 10.0, "seconds"),
    "ai_icebreaker": (5, 10.0, "seconds"),
    "ai_qualifier": (5, 10.0, "seconds"),
    "webhook": (10, 5.0, "seconds"),
    "push_crm": (10, 5.0, "seconds"),
    "clean_data": (25, 0.0, "seconds"),
    "update_lead": (25, 0.0, "seconds"),
    "move_to_lead_set": (25, 0.0, "seconds"),
    "check_generic_email": (25, 0.0, "seconds"),
    "verify_email_mx": (25, 0.0, "seconds"),
    "condition": (25, 0.0, "seconds"),
    "ab_split": (25, 0.0, "seconds"),
    "delay": (25, 0.0, "seconds"),
}


@dataclass(frozen=True)
class NodeBatchConfig:
    batch_size: int
    delay_amount: float
    delay_unit: str
    delay_delta: timedelta
    jitter_min_s: float
    jitter_max_s: float
    max_outbox_batches: int  # 0 = unlimited
    backpressure_mode: str  # "outbox" | "strict_wait"
    item_timeout_minutes: float  # 0 = disabled


def default_batch_tuple(node_type: str | None) -> tuple[int, float, str]:
    if node_type and node_type in DEFAULT_BATCH_BY_NODE_TYPE:
        return DEFAULT_BATCH_BY_NODE_TYPE[node_type]
    return (DEFAULT_BATCH_SIZE, DEFAULT_BATCH_DELAY_AMOUNT, DEFAULT_BATCH_DELAY_UNIT)


def get_node_batch_settings(
    data: dict[str, Any] | None, *, node_type: str | None = None
) -> NodeBatchConfig:
    """Return full typed batching/backpressure configuration for a node."""
    d = data or {}
    def_size, def_amt, def_unit = default_batch_tuple(node_type)

    raw_size = d.get("batchSize")
    try:
        batch_size = int(raw_size) if raw_size is not None and raw_size != "" else def_size
    except (TypeError, ValueError):
        batch_size = def_size
    batch_size = max(1, min(MAX_BATCH_SIZE, batch_size))

    raw_amount = d.get("batchDelayAmount")
    try:
        amount = float(raw_amount) if raw_amount is not None and raw_amount != "" else def_amt
    except (TypeError, ValueError):
        amount = def_amt
    amount = max(0.0, amount)

    unit = str(d.get("batchDelayUnit") or def_unit).strip().lower()
    if unit not in _UNIT_SECONDS:
        unit = def_unit
    delta = timedelta(seconds=amount * _UNIT_SECONDS[unit])

    try:
        j_min = max(0.0, float(d.get("batchDelayJitterMin") or 0.0))
    except (TypeError, ValueError):
        j_min = 0.0
    try:
        j_max = max(0.0, float(d.get("batchDelayJitterMax") or 0.0))
    except (TypeError, ValueError):
        j_max = 0.0
    if j_max < j_min:
        j_max = j_min

    try:
        max_ob = max(0, min(MAX_OUTBOX_BATCHES, int(d.get("maxOutboxBatches") or 0)))
    except (TypeError, ValueError):
        max_ob = 0

    bp_mode = str(d.get("backpressureMode") or "outbox").strip().lower()
    if bp_mode not in BACKPRESSURE_MODES:
        bp_mode = "outbox"

    try:
        timeout_m = max(0.0, float(d.get("batchItemTimeoutMinutes") or 0.0))
    except (TypeError, ValueError):
        timeout_m = 0.0

    return NodeBatchConfig(
        batch_size=batch_size,
        delay_amount=amount,
        delay_unit=unit,
        delay_delta=delta,
        jitter_min_s=j_min,
        jitter_max_s=j_max,
        max_outbox_batches=max_ob,
        backpressure_mode=bp_mode,
        item_timeout_minutes=timeout_m,
    )


def get_node_batch_config(
    data: dict[str, Any] | None, *, node_type: str | None = None
) -> tuple[int, float, str, timedelta]:
    """Backwards-compatible tuple helper `(batch_size, delay_amount, delay_unit, delay_delta)`."""
    cfg = get_node_batch_settings(data, node_type=node_type)
    return cfg.batch_size, cfg.delay_amount, cfg.delay_unit, cfg.delay_delta


def parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", ""))
        return dt.replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def clone_runtime(automation: Automation) -> dict[str, Any]:
    raw = automation.node_runtime_json
    if isinstance(raw, dict):
        return copy.deepcopy(raw)
    return {}


def get_node_runtime(runtime: dict[str, Any], node_id: str) -> dict[str, Any]:
    entry = runtime.get(node_id)
    if not isinstance(entry, dict):
        entry = {}
        runtime[node_id] = entry
    entry.setdefault("status", "idle")
    entry.setdefault("paused", False)
    entry.setdefault("activeBatchId", None)
    entry.setdefault("activeBatchSeq", None)
    entry.setdefault("activeBatchSize", 0)
    entry.setdefault("cooldownUntil", None)
    entry.setdefault("lastBatchCompletedAt", None)
    entry.setdefault("appliedCooldownSeconds", None)
    entry.setdefault("totalBatchesProcessed", 0)
    entry.setdefault("totalItemsProcessed", 0)
    entry.setdefault("totalTimedOutItems", 0)
    entry.setdefault("lastBatchCount", 0)
    return entry


def allocate_batch_seq(runtime: dict[str, Any]) -> int:
    meta = runtime.get("_meta")
    if not isinstance(meta, dict):
        meta = {}
        runtime["_meta"] = meta
    seq = int(meta.get("nextBatchSeq") or 1)
    meta["nextBatchSeq"] = seq + 1
    return seq


def effective_cooldown_until(
    rt: dict[str, Any],
    delay_delta: timedelta,
    *,
    jitter_max_s: float = 0.0,
) -> datetime | None:
    """Compute when a node's post-batch cooldown expires.

    Preserves applied random jitter while still unblocking immediately if the
    user shortens the node's base delay below the remaining cooldown.
    """
    last_done = parse_iso_utc(rt.get("lastBatchCompletedAt"))
    stored_cd = parse_iso_utc(rt.get("cooldownUntil"))
    max_allowed_s = delay_delta.total_seconds() + max(0.0, jitter_max_s)

    if last_done is None:
        return stored_cd
    if max_allowed_s <= 0:
        return None

    ceiling = last_done + timedelta(seconds=max_allowed_s)
    if stored_cd is not None:
        return min(stored_cd, ceiling)
    # If cooldown was explicitly cleared (e.g. via Reset Cooldown), keep it cleared
    if rt.get("cooldownCleared"):
        return None
    return last_done + delay_delta


def is_node_accepting(
    rt: dict[str, Any],
    delay_delta: timedelta,
    now_utc: datetime,
    *,
    in_batch_count: int = 0,
    jitter_max_s: float = 0.0,
    backpressure_mode: str = "outbox",
    max_outbox_batches: int = 0,
    outbox_batches_by_target: dict[str, int] | None = None,
) -> tuple[bool, datetime | None, str | None]:
    """Return `(accepting, ready_at_if_blocked, block_reason)` for a node."""
    if rt.get("paused"):
        return False, None, "paused"

    if rt.get("activeBatchId") and in_batch_count > 0:
        return False, None, "processing"

    cd_until = effective_cooldown_until(rt, delay_delta, jitter_max_s=jitter_max_s)
    if cd_until is not None and cd_until > now_utc:
        return False, cd_until, "cooldown"

    if outbox_batches_by_target:
        total_outbox = sum(outbox_batches_by_target.values())
        if backpressure_mode == "strict_wait" and total_outbox > 0:
            return False, None, "backpressure_strict"
        if max_outbox_batches > 0 and any(
            cnt >= max_outbox_batches for cnt in outbox_batches_by_target.values()
        ):
            return False, None, "backpressure_cap"

    return True, None, None


def get_queue_meta(enrollment: AutomationEnrollment) -> dict[str, Any]:
    state = enrollment.node_state_json
    if isinstance(state, dict) and isinstance(state.get("_queue"), dict):
        return dict(state["_queue"])
    return {}


def set_queue_meta(enrollment: AutomationEnrollment, meta: dict[str, Any] | None) -> None:
    state = dict(enrollment.node_state_json or {})
    if meta is None:
        state.pop("_queue", None)
    else:
        state["_queue"] = dict(meta)
    enrollment.node_state_json = state


def upsert_queue_row(
    db: Session,
    *,
    automation_id: uuid.UUID,
    enrollment: AutomationEnrollment,
    state: str,
    target_node_id: str,
    parent_node_id: str | None = None,
    source_handle: str = "default",
    batch_id: str | None = None,
    batch_seq: int = 0,
    item_index: int = 0,
    next_execute_at: datetime | None = None,
    accepted_at: datetime | None = None,
    enqueued_at: datetime | None = None,
    now_utc: datetime | None = None,
) -> AutomationNodeQueue:
    """Keep both indexed `automation_node_queue` and `node_state_json._queue` in sync."""
    now = now_utc or utc_now()
    eq_at = enqueued_at or now
    row = db.execute(
        select(AutomationNodeQueue).where(AutomationNodeQueue.enrollment_id == enrollment.id)
    ).scalar_one_or_none()
    if row is None:
        row = AutomationNodeQueue(
            automation_id=automation_id,
            enrollment_id=enrollment.id,
            parent_node_id=parent_node_id,
            target_node_id=target_node_id,
            source_handle=source_handle or "default",
            state=state,
            batch_id=batch_id,
            batch_seq=batch_seq,
            item_index=item_index,
            next_execute_at=next_execute_at,
            accepted_at=accepted_at,
            enqueued_at=eq_at,
            updated_at=now,
        )
        db.add(row)
    else:
        row.parent_node_id = parent_node_id
        row.target_node_id = target_node_id
        row.source_handle = source_handle or "default"
        row.state = state
        row.batch_id = batch_id
        row.batch_seq = batch_seq
        row.item_index = item_index
        row.next_execute_at = next_execute_at
        if accepted_at is not None or state != "in_batch":
            row.accepted_at = accepted_at
        row.enqueued_at = eq_at
        row.updated_at = now

    meta: dict[str, Any] = {
        "state": state,
        "targetNodeId": target_node_id,
        "parentNodeId": parent_node_id,
        "sourceHandle": source_handle or "default",
        "batchId": batch_id,
        "batchSeq": batch_seq,
        "itemIndex": item_index,
        "enqueuedAt": eq_at.isoformat(),
    }
    if accepted_at is not None:
        meta["acceptedAt"] = accepted_at.isoformat()
    set_queue_meta(enrollment, meta)
    return row


def delete_queue_row(
    db: Session, enrollment: AutomationEnrollment, *, clear_meta: bool = True
) -> None:
    db.execute(
        delete(AutomationNodeQueue).where(AutomationNodeQueue.enrollment_id == enrollment.id)
    )
    if clear_meta:
        set_queue_meta(enrollment, None)


def clear_automation_queue_rows(db: Session, automation_id: uuid.UUID) -> None:
    db.execute(
        delete(AutomationNodeQueue).where(AutomationNodeQueue.automation_id == automation_id)
    )


def backfill_missing_queue_rows(
    db: Session,
    automation: Automation,
    nodes_by_id: dict[str, dict[str, Any]],
    now_utc: datetime,
) -> int:
    """Ensure every running enrollment has a row in `automation_node_queue`."""
    existing_ids = set(
        db.execute(
            select(AutomationNodeQueue.enrollment_id).where(
                AutomationNodeQueue.automation_id == automation.id
            )
        )
        .scalars()
        .all()
    )
    running = (
        db.execute(
            select(AutomationEnrollment).where(
                AutomationEnrollment.automation_id == automation.id,
                AutomationEnrollment.status.in_(tuple(ENROLLMENT_RUNNING_STATUSES)),
            )
        )
        .scalars()
        .all()
    )
    created = 0
    for idx, enr in enumerate(running):
        if enr.id in existing_ids:
            continue
        nid = enr.current_node_id
        if not nid or nid not in nodes_by_id:
            continue
        q = get_queue_meta(enr)
        q_state = str(q.get("state") or "inbox")
        if q_state not in {"inbox", "outbox", "in_batch", "waiting_node"}:
            q_state = "inbox"
        eq_at = parse_iso_utc(q.get("enqueuedAt")) or enr.enrolled_at or now_utc
        acc_at = parse_iso_utc(q.get("acceptedAt"))
        db.add(
            AutomationNodeQueue(
                automation_id=automation.id,
                enrollment_id=enr.id,
                parent_node_id=q.get("parentNodeId"),
                target_node_id=nid,
                source_handle=str(q.get("sourceHandle") or "default"),
                state=q_state,
                batch_id=q.get("batchId"),
                batch_seq=int(q.get("batchSeq") or 0),
                item_index=int(q.get("itemIndex") or idx),
                next_execute_at=enr.next_execute_at,
                accepted_at=acc_at,
                enqueued_at=eq_at,
                updated_at=now_utc,
            )
        )
        created += 1
    if created:
        db.flush()
    return created


def fetch_outbox_batches_by_target(
    db: Session, automation_id: uuid.UUID
) -> dict[str, dict[str, int]]:
    """Return `{parent_node_id: {target_node_id: distinct_batch_count}}` using the index."""
    rows = db.execute(
        select(
            AutomationNodeQueue.parent_node_id,
            AutomationNodeQueue.target_node_id,
            func.count(func.distinct(AutomationNodeQueue.batch_id)),
        )
        .where(
            AutomationNodeQueue.automation_id == automation_id,
            AutomationNodeQueue.state == "outbox",
            AutomationNodeQueue.parent_node_id.is_not(None),
        )
        .group_by(AutomationNodeQueue.parent_node_id, AutomationNodeQueue.target_node_id)
    ).all()
    out: dict[str, dict[str, int]] = {}
    for parent_id, target_id, cnt in rows:
        if parent_id:
            out.setdefault(str(parent_id), {})[str(target_id)] = max(1, int(cnt or 0))
    return out


def fifo_sort_key(enrollment: AutomationEnrollment) -> tuple[Any, ...]:
    """Strict FIFO ordering key: firstly completed batch first, then item order."""
    q = get_queue_meta(enrollment)
    seq = q.get("batchSeq")
    has_seq = 1 if seq is not None else 0
    seq_val = int(seq) if seq is not None else 0
    enqueued_at = str(q.get("enqueuedAt") or enrollment.enrolled_at.isoformat())
    item_idx = int(q.get("itemIndex") or 0)
    return (
        has_seq,
        seq_val,
        enqueued_at,
        item_idx,
        enrollment.enrolled_at.isoformat(),
        str(enrollment.id),
    )


def mark_node_batch_started(
    rt: dict[str, Any],
    *,
    batch_id: str,
    batch_seq: int,
    batch_size: int,
) -> None:
    rt["status"] = "processing"
    rt["cooldownCleared"] = False
    rt["activeBatchId"] = batch_id
    rt["activeBatchSeq"] = batch_seq
    rt["activeBatchSize"] = batch_size


def mark_node_batch_completed(
    rt: dict[str, Any],
    *,
    delay_delta: timedelta,
    processed_count: int,
    now_utc: datetime,
    jitter_min_s: float = 0.0,
    jitter_max_s: float = 0.0,
    timed_out_count: int = 0,
) -> datetime | None:
    """Close an active batch, record counters, and enter post-batch cooldown (+ optional jitter)."""
    rt["activeBatchId"] = None
    rt["activeBatchSeq"] = None
    rt["activeBatchSize"] = 0
    rt["cooldownCleared"] = False
    rt["lastBatchCompletedAt"] = now_utc.isoformat()
    rt["lastBatchCount"] = processed_count
    rt["totalBatchesProcessed"] = int(rt.get("totalBatchesProcessed") or 0) + 1
    rt["totalItemsProcessed"] = int(rt.get("totalItemsProcessed") or 0) + processed_count
    if timed_out_count > 0:
        rt["totalTimedOutItems"] = int(rt.get("totalTimedOutItems") or 0) + timed_out_count

    base_s = max(0.0, delay_delta.total_seconds())
    jitter_s = (
        random.uniform(jitter_min_s, jitter_max_s)
        if jitter_max_s > 0 and jitter_max_s >= jitter_min_s
        else 0.0
    )
    total_s = base_s + jitter_s
    rt["appliedCooldownSeconds"] = round(total_s, 2)

    if total_s > 0:
        cd_until = now_utc + timedelta(seconds=total_s)
        rt["status"] = "cooldown"
        rt["cooldownUntil"] = cd_until.isoformat()
        return cd_until

    rt["status"] = "idle"
    rt["cooldownUntil"] = None
    return None


def reset_runtime_on_stop(runtime: dict[str, Any]) -> dict[str, Any]:
    """Clear active processing locks when an automation is stopped."""
    next_rt = copy.deepcopy(runtime) if isinstance(runtime, dict) else {}
    for key, val in list(next_rt.items()):
        if key == "_meta" or not isinstance(val, dict):
            continue
        val["status"] = "idle"
        val["activeBatchId"] = None
        val["activeBatchSeq"] = None
        val["activeBatchSize"] = 0
        val["cooldownUntil"] = None
    return next_rt


def topological_node_order(
    nodes_by_id: dict[str, dict[str, Any]],
    outgoing: dict[str, list[dict]],
) -> list[str]:
    """Return BFS topological order starting from entry nodes (`start` / `schedule_trigger`)."""
    starts = [
        nid
        for nid, n in nodes_by_id.items()
        if n.get("type") in {"start", "schedule_trigger"}
    ]
    ordered: list[str] = []
    seen: set[str] = set()
    q: deque[str] = deque(starts)
    while q:
        nid = q.popleft()
        if nid in seen or nid not in nodes_by_id:
            continue
        seen.add(nid)
        ordered.append(nid)
        for edge in outgoing.get(nid, []):
            tgt = str(edge.get("target") or "")
            if tgt in nodes_by_id and tgt not in seen:
                q.append(tgt)
    for nid in nodes_by_id:
        if nid not in seen:
            ordered.append(nid)
    return ordered


def new_batch_id() -> str:
    return f"b-{uuid.uuid4().hex[:10]}"


def compute_node_queue_telemetry(
    db: Session,
    automation: Automation,
    nodes_by_id: dict[str, dict[str, Any]],
    now_utc: datetime,
) -> dict[str, dict[str, Any]]:
    """Build live per-node batch/cooldown/queue telemetry from indexed `automation_node_queue`."""
    runtime = clone_runtime(automation)
    backfill_missing_queue_rows(db, automation, nodes_by_id, now_utc)

    q_rows = (
        db.execute(
            select(AutomationNodeQueue).where(
                AutomationNodeQueue.automation_id == automation.id
            )
        )
        .scalars()
        .all()
    )

    inbox_counts: dict[str, int] = {}
    inbox_batches: dict[str, set[str]] = {}
    in_batch_counts: dict[str, int] = {}
    waiting_node_counts: dict[str, int] = {}
    outbox_counts: dict[str, int] = {}
    outbox_batches: dict[str, set[str]] = {}
    outbox_batches_by_parent_target: dict[str, dict[str, set[str]]] = {}

    for row in q_rows:
        nid = row.target_node_id
        batch_key = row.batch_id or f"seq-{row.batch_seq}"
        if row.state == "in_batch":
            in_batch_counts[nid] = in_batch_counts.get(nid, 0) + 1
        elif row.state == "waiting_node":
            waiting_node_counts[nid] = waiting_node_counts.get(nid, 0) + 1
        elif row.state == "outbox":
            inbox_counts[nid] = inbox_counts.get(nid, 0) + 1
            inbox_batches.setdefault(nid, set()).add(batch_key)
            if row.parent_node_id:
                pid = row.parent_node_id
                outbox_counts[pid] = outbox_counts.get(pid, 0) + 1
                outbox_batches.setdefault(pid, set()).add(batch_key)
                outbox_batches_by_parent_target.setdefault(pid, {}).setdefault(
                    nid, set()
                ).add(batch_key)
        else:
            inbox_counts[nid] = inbox_counts.get(nid, 0) + 1

    telemetry: dict[str, dict[str, Any]] = {}
    for nid, node in nodes_by_id.items():
        ntype = str(node.get("type") or "")
        rt = get_node_runtime(runtime, nid)

        if ntype in {"start", "schedule_trigger"}:
            paused = bool(rt.get("paused"))
            entry_tel: dict[str, Any] = {
                "status": "paused" if paused else "idle",
                "paused": paused,
                "accepting": not paused,
                "blockReason": "paused" if paused else None,
                "batchSize": 0,
                "batchDelayAmount": 0.0,
                "batchDelayUnit": DEFAULT_BATCH_DELAY_UNIT,
                "batchDelayJitterMin": 0.0,
                "batchDelayJitterMax": 0.0,
                "maxOutboxBatches": 0,
                "backpressureMode": "outbox",
                "batchItemTimeoutMinutes": 0.0,
                "cooldownUntil": None,
                "cooldownRemainingS": 0,
                "appliedCooldownSeconds": None,
                "lastBatchCompletedAt": None,
                "activeBatchId": None,
                "inBatchCount": 0,
                "waitingInNodeCount": 0,
                "inboxCount": inbox_counts.get(nid, 0),
                "inboxBatches": 0,
                "outboxCount": 0,
                "outboxBatches": 0,
                "totalBatchesProcessed": 0,
                "totalItemsProcessed": 0,
                "totalTimedOutItems": 0,
                "lastBatchCount": 0,
            }
            if ntype == "schedule_trigger":
                entry_tel["nextRunAt"] = rt.get("nextRunAt")
                entry_tel["lastRunAt"] = rt.get("lastRunAt")
                entry_tel["lastEnrolledCount"] = int(rt.get("lastEnrolledCount") or 0)
                entry_tel["lastError"] = rt.get("lastError")
            telemetry[nid] = entry_tel
            continue

        cfg = get_node_batch_settings(node.get("data"), node_type=ntype)
        in_batch = in_batch_counts.get(nid, 0)
        ob_by_tgt = {
            tgt: len(bset)
            for tgt, bset in (outbox_batches_by_parent_target.get(nid) or {}).items()
        }
        accepting, ready_at, block_reason = is_node_accepting(
            rt,
            cfg.delay_delta,
            now_utc,
            in_batch_count=in_batch,
            jitter_max_s=cfg.jitter_max_s,
            backpressure_mode=cfg.backpressure_mode,
            max_outbox_batches=cfg.max_outbox_batches,
            outbox_batches_by_target=ob_by_tgt,
        )

        if rt.get("paused"):
            live_status = "paused"
        elif in_batch > 0:
            live_status = "processing"
        elif block_reason == "cooldown" and ready_at is not None:
            live_status = "cooldown"
        elif block_reason in {"backpressure_strict", "backpressure_cap"}:
            live_status = "blocked"
        else:
            live_status = "idle"

        remaining_s = (
            max(0, int((ready_at - now_utc).total_seconds()))
            if ready_at is not None and ready_at > now_utc
            else 0
        )

        telemetry[nid] = {
            "status": live_status,
            "paused": bool(rt.get("paused")),
            "accepting": accepting,
            "blockReason": block_reason,
            "batchSize": cfg.batch_size,
            "batchDelayAmount": cfg.delay_amount,
            "batchDelayUnit": cfg.delay_unit,
            "batchDelayJitterMin": cfg.jitter_min_s,
            "batchDelayJitterMax": cfg.jitter_max_s,
            "maxOutboxBatches": cfg.max_outbox_batches,
            "backpressureMode": cfg.backpressure_mode,
            "batchItemTimeoutMinutes": cfg.item_timeout_minutes,
            "cooldownUntil": ready_at.isoformat() if ready_at else None,
            "cooldownRemainingS": remaining_s,
            "appliedCooldownSeconds": rt.get("appliedCooldownSeconds"),
            "lastBatchCompletedAt": rt.get("lastBatchCompletedAt"),
            "activeBatchId": rt.get("activeBatchId") if in_batch > 0 else None,
            "inBatchCount": in_batch,
            "waitingInNodeCount": waiting_node_counts.get(nid, 0),
            "inboxCount": inbox_counts.get(nid, 0),
            "inboxBatches": len(inbox_batches.get(nid, set())),
            "outboxCount": outbox_counts.get(nid, 0),
            "outboxBatches": len(outbox_batches.get(nid, set())),
            "totalBatchesProcessed": int(rt.get("totalBatchesProcessed") or 0),
            "totalItemsProcessed": int(rt.get("totalItemsProcessed") or 0),
            "totalTimedOutItems": int(rt.get("totalTimedOutItems") or 0),
            "lastBatchCount": int(rt.get("lastBatchCount") or 0),
        }

    return telemetry


def compute_edge_queue_telemetry(
    db: Session,
    automation: Automation,
) -> dict[str, dict[str, int]]:
    """Return `{edge_id: {count, batches}}` for every outgoing edge holding queued outbox items."""
    edges = (automation.graph_json or {}).get("edges") or []
    rows = (
        db.execute(
            select(AutomationNodeQueue).where(
                AutomationNodeQueue.automation_id == automation.id,
                AutomationNodeQueue.state == "outbox",
            )
        )
        .scalars()
        .all()
    )

    by_triple: dict[tuple[str, str, str], list[str]] = {}
    for r in rows:
        key = (
            str(r.parent_node_id or ""),
            str(r.target_node_id or ""),
            str(r.source_handle or "default").lower(),
        )
        by_triple.setdefault(key, []).append(r.batch_id or f"seq-{r.batch_seq}")

    out: dict[str, dict[str, int]] = {}
    for edge in edges:
        if not isinstance(edge, dict) or not edge.get("id"):
            continue
        eid = str(edge["id"])
        src = str(edge.get("source") or "")
        tgt = str(edge.get("target") or "")
        handle = str(edge.get("sourceHandle") or "default").lower()
        items = by_triple.get((src, tgt, handle)) or []
        if not items and handle == "default":
            # Also match empty handle rows just in case
            items = by_triple.get((src, tgt, "")) or []
        if items:
            out[eid] = {"count": len(items), "batches": len(set(items))}
    return out


def inspect_node_queues(
    db: Session,
    automation: Automation,
    node_id: str,
) -> dict[str, Any]:
    """Return detailed grouped leads inside a node's inbox, active batch, timers, and outbox."""
    rows = db.execute(
        select(AutomationNodeQueue, AutomationEnrollment, Result)
        .join(AutomationEnrollment, AutomationEnrollment.id == AutomationNodeQueue.enrollment_id)
        .join(Result, Result.id == AutomationEnrollment.result_id)
        .where(
            AutomationNodeQueue.automation_id == automation.id,
            (AutomationNodeQueue.target_node_id == node_id)
            | (
                (AutomationNodeQueue.parent_node_id == node_id)
                & (AutomationNodeQueue.state == "outbox")
            ),
        )
        .order_by(
            AutomationNodeQueue.batch_seq.asc(),
            AutomationNodeQueue.item_index.asc(),
            AutomationNodeQueue.enqueued_at.asc(),
        )
        .limit(200)
    ).all()

    def _serialize(
        q: AutomationNodeQueue, enr: AutomationEnrollment, res: Result
    ) -> dict[str, Any]:
        return {
            "enrollmentId": str(enr.id),
            "leadName": res.name,
            "email": enr.recipient_email or res.email,
            "status": enr.status,
            "state": q.state,
            "batchId": q.batch_id,
            "batchSeq": q.batch_seq,
            "sourceHandle": q.source_handle,
            "targetNodeId": q.target_node_id,
            "parentNodeId": q.parent_node_id,
            "nextExecuteAt": q.next_execute_at.isoformat() if q.next_execute_at else None,
            "acceptedAt": q.accepted_at.isoformat() if q.accepted_at else None,
            "enqueuedAt": q.enqueued_at.isoformat(),
        }

    inbox: list[dict[str, Any]] = []
    in_batch: list[dict[str, Any]] = []
    waiting_node: list[dict[str, Any]] = []
    outbox: list[dict[str, Any]] = []

    for q, enr, res in rows:
        item = _serialize(q, enr, res)
        if q.target_node_id == node_id and q.state == "in_batch":
            in_batch.append(item)
        elif q.target_node_id == node_id and q.state == "waiting_node":
            waiting_node.append(item)
        elif q.target_node_id == node_id and q.state in {"inbox", "outbox"}:
            inbox.append(item)
        if q.parent_node_id == node_id and q.state == "outbox":
            outbox.append(item)

    return {
        "nodeId": node_id,
        "inbox": inbox,
        "inBatch": in_batch,
        "waitingInNode": waiting_node,
        "outbox": outbox,
    }
