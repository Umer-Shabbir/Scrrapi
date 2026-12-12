"""Dry-run workflow simulator: trace a single lead without sending or mutating data."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.runtime_settings import get_score_weights
from app.db.models.marketing import Automation, AutomationEnrollment, EmailAccount
from app.db.models.result import Result
from app.marketing.batching import get_node_batch_config
from app.marketing.engine import _load_suppression_entries, evaluate_condition
from app.marketing.enrichment.runner import ENRICHMENT_NODE_TYPES
from app.marketing.graph import extract_node_account_ids, index_graph, next_node_id
from app.marketing.time_utils import utc_now
from app.marketing.tokens import build_lead_context, extract_primary_email, render_template
from app.scraping.common.generic_email import is_generic_email
from app.scraping.common.suppression import result_is_suppressed


def simulate_workflow(
    db: Session,
    automation: Automation,
    result: Result,
    *,
    simulate_replied: bool = False,
    simulate_bounced: bool = False,
    simulate_ab_variant: str = "a",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Walk the workflow graph for one lead and return a full step-by-step trace."""
    now = now_utc or utc_now()
    nodes_by_id, outgoing = index_graph(automation.graph_json or {})
    start_node = next(
        (n for n in nodes_by_id.values() if n.get("type") == "start"),
        None,
    )
    if start_node is None:
        return {"ok": False, "error": "Workflow has no Start node", "trace": []}

    suppressed = False
    if automation.respect_suppression:
        entries = _load_suppression_entries(db)
        suppressed = bool(result.suppressed) or result_is_suppressed(result, entries)

    primary_email = extract_primary_email(result.email)
    fake_enrollment = AutomationEnrollment(
        id=uuid.uuid4(),
        automation_id=automation.id,
        result_id=result.id,
        dedupe_key="sim",
        recipient_email=primary_email,
        status="active",
        replied_at=now if simulate_replied else None,
        bounced_at=now if simulate_bounced else None,
    )
    score_weights = get_score_weights(db)
    trace: list[dict[str, Any]] = []

    if suppressed:
        trace.append(
            {
                "nodeId": str(start_node["id"]),
                "nodeType": "start",
                "label": "Lead Set Trigger",
                "action": "suppressed",
                "summary": "Would skip immediately because this lead is suppressed.",
            }
        )
        return {
            "ok": True,
            "lead": {"id": str(result.id), "name": result.name, "email": primary_email},
            "suppressed": True,
            "trace": trace,
        }

    cursor: str | None = str(start_node["id"])
    sim_time = now
    for _step in range(30):
        if not cursor or cursor not in nodes_by_id:
            break
        node = nodes_by_id[cursor]
        ntype = str(node.get("type") or "")
        data = node.get("data") or {}
        label = str(data.get("label") or ntype)

        if ntype == "start":
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "entered",
                    "summary": f"Enrolls {result.name or 'lead'} ({primary_email or 'no email'})",
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype in {"send_gmail", "send_smtp"}:
            acc_ids = extract_node_account_ids(data)
            account = None
            if acc_ids:
                try:
                    account = db.get(EmailAccount, uuid.UUID(acc_ids[0]))
                except ValueError:
                    account = None
            ctx = build_lead_context(result, account)
            ctx["unsubscribe_url"] = "https://example.local/api/marketing/unsubscribe/preview"
            subj = render_template(str(data.get("subject") or ""), ctx, spintax_seed=str(result.id))
            body = render_template(
                str(data.get("bodyText") or ""), ctx, spintax_seed=str(result.id)
            )
            if not primary_email:
                trace.append(
                    {
                        "nodeId": cursor,
                        "nodeType": ntype,
                        "label": label,
                        "action": "skipped",
                        "summary": "Would skip: lead has no valid email address.",
                        "simulatedAt": sim_time.isoformat() + "Z",
                    }
                )
                break
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "would_send",
                    "summary": (
                        f"Would send to {primary_email}"
                        + (f" via pool of {len(acc_ids)} account(s)" if len(acc_ids) > 1 else "")
                    ),
                    "subject": subj,
                    "bodyText": body,
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "delay":
            amt = float(data.get("amount") or 0)
            unit = str(data.get("unit") or "hours").lower()
            mult = {"minutes": 60, "hours": 3600, "days": 86400}.get(unit, 3600)
            sim_time = sim_time + timedelta(seconds=amt * mult)
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "wait",
                    "summary": (
                        f"Waits {amt:g} {unit} "
                        f"(resumes ~{sim_time.strftime('%b %d %H:%M UTC')})"
                    ),
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "condition":
            matched = evaluate_condition(data, fake_enrollment, result, score_weights, db=db)
            branch = "true" if matched else "false"
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": f"branch_{branch}",
                    "summary": f"Rule '{data.get('ruleType')}' → {branch.upper()}",
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor, branch)
        elif ntype == "ab_split":
            variant = "b" if simulate_ab_variant.lower() == "b" else "a"
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": f"split_{variant}",
                    "summary": (
                        f"Simulated Variant {variant.upper()} "
                        f"({data.get('variantAPercent', 50)}% A)"
                    ),
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor, variant)
        elif ntype == "webhook":
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "would_webhook",
                    "summary": f"Would {data.get('method', 'POST')} {data.get('url', '')}",
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "update_lead":
            changes = []
            if data.get("setStatus"):
                changes.append(f"status={data['setStatus']}")
            if data.get("addTags"):
                changes.append(f"+tags({', '.join(data['addTags'])})")
            if data.get("removeTags"):
                changes.append(f"-tags({', '.join(data['removeTags'])})")
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "would_update",
                    "summary": f"Would update lead: {', '.join(changes) or 'no-op'}",
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype in ENRICHMENT_NODE_TYPES:
            branch: str | None = None
            if ntype == "check_generic_email":
                is_gen = not primary_email or is_generic_email(primary_email)
                branch = "generic" if is_gen else "personal"
                summary = f"Would route email down {branch.upper()} branch"
            elif ntype == "verify_email_mx":
                branch = "valid" if primary_email else "invalid"
                summary = f"Would verify MX record (simulated: {branch.upper()})"
            elif ntype == "ai_qualifier":
                branch = "qualified"
                summary = "Would evaluate AI criteria (simulated: QUALIFIED)"
            else:
                summary = f"Would run enrichment step '{ntype}' on lead"
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": f"branch_{branch}" if branch else "would_enrich",
                    "summary": summary,
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = (
                next_node_id(outgoing, cursor, branch)
                if branch
                else next_node_id(outgoing, cursor)
            )
        elif ntype == "stop":
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "completed",
                    "summary": "Ends sequence.",
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            break
        else:
            break

    for item in trace:
        if "batchNote" not in item:
            n_obj = nodes_by_id.get(item.get("nodeId", ""))
            if n_obj:
                bs, bd, bu, bdelta = get_node_batch_config(
                    n_obj.get("data"), node_type=str(n_obj.get("type") or "")
                )
                item["batchNote"] = (
                    f"batch {bs} · {bd:g}{bu[0]} cooldown"
                    if bdelta.total_seconds() > 0
                    else f"batch {bs}"
                )

    return {
        "ok": True,
        "lead": {"id": str(result.id), "name": result.name, "email": primary_email},
        "suppressed": False,
        "trace": trace,
    }
