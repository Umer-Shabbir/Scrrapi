"""Pure workflow graph validator and traversal helpers for Marketing Automations."""

from __future__ import annotations

from collections import deque
from typing import Any

from app.marketing.batching import (
    BACKPRESSURE_MODES,
    BATCH_DELAY_UNITS,
    MAX_BATCH_SIZE,
    MAX_OUTBOX_BATCHES,
)
from app.marketing.conditions import (
    CONDITION_RULE_TYPES,
    FIELD_REQUIRED_RULES,
    VALUE_REQUIRED_RULES,
)

NODE_TYPES = (
    "start",
    "send_gmail",
    "send_smtp",
    "delay",
    "condition",
    "ab_split",
    "webhook",
    "update_lead",
    "stop",
    # Enrichment, AI & CRM nodes
    "find_website",
    "deep_crawl",
    "registry_lookup",
    "xray_lookup",
    "pattern_verify",
    "waterfall_enrich",
    "check_generic_email",
    "verify_email_mx",
    "tech_fingerprint",
    "site_audit",
    "clean_data",
    "ai_icebreaker",
    "ai_qualifier",
    "move_to_lead_set",
    "push_crm",
)

BRANCH_HANDLES_BY_TYPE: dict[str, set[str]] = {
    "condition": {"true", "false"},
    "ab_split": {"a", "b"},
    "check_generic_email": {"generic", "personal"},
    "verify_email_mx": {"valid", "invalid"},
    "ai_qualifier": {"qualified", "disqualified"},
}

DELAY_UNITS = ("minutes", "hours", "days")

LEAD_FIELD_OPTIONS = (
    "email",
    "phone",
    "mobile_phone",
    "website",
    "decision_maker",
    "city",
    "state",
    "category",
    "pain_points",
    "ai_icebreaker",
    "tech_stack",
    "facebook",
    "instagram",
    "linkedin",
)


def default_graph() -> dict[str, Any]:
    return {
        "nodes": [
            {
                "id": "start-1",
                "type": "start",
                "position": {"x": 280, "y": 60},
                "data": {"label": "Lead Set Trigger"},
            }
        ],
        "edges": [],
        "viewport": {"x": 0, "y": 0, "zoom": 1},
    }


def extract_node_account_ids(data: dict[str, Any]) -> list[str]:
    """Return sender pool account IDs, supporting both `accountIds` and legacy `accountId`."""
    ids: list[str] = []
    raw_list = data.get("accountIds")
    if isinstance(raw_list, list):
        for item in raw_list:
            cleaned = str(item or "").strip()
            if cleaned and cleaned not in ids:
                ids.append(cleaned)
    single = str(data.get("accountId") or "").strip()
    if single and single not in ids:
        ids.insert(0, single)
    return ids


def index_graph(graph: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict]]]:
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    nodes_by_id = {str(n["id"]): n for n in nodes if isinstance(n, dict) and n.get("id")}
    outgoing: dict[str, list[dict]] = {nid: [] for nid in nodes_by_id}
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        src = str(edge.get("source") or "")
        tgt = str(edge.get("target") or "")
        if src in nodes_by_id and tgt in nodes_by_id:
            outgoing[src].append(edge)
    return nodes_by_id, outgoing


def next_node_id(
    outgoing_by_source: dict[str, list[dict]],
    source_id: str,
    handle: str = "default",
) -> str | None:
    edges = outgoing_by_source.get(source_id) or []
    if not edges:
        return None
    if handle != "default":
        for edge in edges:
            src_handle = str(edge.get("sourceHandle") or "").lower()
            if src_handle == handle.lower():
                return str(edge["target"])
        return None
    return str(edges[0]["target"])


def _has_zero_delay_cycle(
    nodes_by_id: dict[str, dict[str, Any]],
    outgoing: dict[str, list[dict]],
) -> bool:
    state: dict[str, int] = {}

    def dfs(nid: str) -> bool:
        state[nid] = 1
        for edge in outgoing.get(nid, []):
            nxt = str(edge["target"])
            nxt_node = nodes_by_id.get(nxt)
            if nxt_node and nxt_node.get("type") == "delay":
                continue
            if state.get(nxt) == 1:
                return True
            if state.get(nxt, 0) == 0 and dfs(nxt):
                return True
        state[nid] = 2
        return False

    for nid in nodes_by_id:
        node = nodes_by_id[nid]
        if node.get("type") == "delay":
            continue
        if state.get(nid, 0) == 0 and dfs(nid):
            return True
    return False


def validate_graph(
    graph: dict[str, Any] | None,
    owned_accounts: dict[str, str],
    *,
    has_lead_set: bool = True,
) -> dict[str, Any]:
    errors: list[dict[str, str | None]] = []
    warnings: list[dict[str, str | None]] = []

    def err(message: str, node_id: str | None = None) -> None:
        errors.append({"nodeId": node_id, "message": message})

    def warn(message: str, node_id: str | None = None) -> None:
        warnings.append({"nodeId": node_id, "message": message})

    if not graph or not isinstance(graph, dict):
        err("Automation graph is empty")
        return {"valid": False, "errors": errors, "warnings": warnings}

    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    if not nodes:
        err("Add at least a Start node to the canvas")
        return {"valid": False, "errors": errors, "warnings": warnings}

    nodes_by_id, outgoing = index_graph(graph)
    if not has_lead_set:
        err("Assign a Lead Set before activating this automation")

    starts = [n for n in nodes if n.get("type") == "start"]
    if len(starts) == 0:
        err("Workflow must include exactly one Start node")
    elif len(starts) > 1:
        err("Workflow can only have one Start node", str(starts[1].get("id")))

    for edge in edges:
        src = str(edge.get("source") or "")
        tgt = str(edge.get("target") or "")
        if src not in nodes_by_id or tgt not in nodes_by_id:
            err("Edge references a missing node")
            continue
        src_node = nodes_by_id[src]
        src_type = str(src_node.get("type") or "")
        handle = str(edge.get("sourceHandle") or "default").lower()
        allowed_handles = BRANCH_HANDLES_BY_TYPE.get(src_type)
        if allowed_handles is not None and handle not in allowed_handles:
            allowed_str = " or ".join(f"'{h}'" for h in sorted(allowed_handles))
            err(f"{src_type} branch edges must use {allowed_str} handles", src)

    for nid, node in nodes_by_id.items():
        ntype = str(node.get("type") or "")
        data = node.get("data") or {}
        if ntype not in NODE_TYPES:
            err(f"Unknown node type '{ntype}'", nid)
            continue

        # Per-node batching & post-batch delay validation (applies to every node)
        raw_bs = data.get("batchSize")
        if raw_bs is not None and raw_bs != "":
            try:
                bs_val = int(raw_bs)
                if bs_val < 1 or bs_val > MAX_BATCH_SIZE:
                    err(f"Batch size must be between 1 and {MAX_BATCH_SIZE}", nid)
            except (TypeError, ValueError):
                err("Batch size must be a whole number", nid)
        raw_bd = data.get("batchDelayAmount")
        if raw_bd is not None and raw_bd != "":
            try:
                bd_val = float(raw_bd)
                if bd_val < 0:
                    err("Post-batch delay cannot be negative", nid)
            except (TypeError, ValueError):
                err("Post-batch delay must be a number", nid)
        raw_bu = data.get("batchDelayUnit")
        if raw_bu is not None and str(raw_bu).strip().lower() not in BATCH_DELAY_UNITS:
            err(f"Invalid post-batch delay unit '{raw_bu}'", nid)

        j_min_b = data.get("batchDelayJitterMin")
        j_max_b = data.get("batchDelayJitterMax")
        if j_min_b is not None or j_max_b is not None:
            try:
                jmin_v = float(j_min_b or 0)
                jmax_v = float(j_max_b or 0)
                if jmin_v < 0 or jmax_v < 0 or jmax_v < jmin_v:
                    err("Post-batch delay jitter must be non-negative with max >= min", nid)
            except (TypeError, ValueError):
                err("Post-batch delay jitter must be numeric", nid)

        raw_mob = data.get("maxOutboxBatches")
        if raw_mob is not None and raw_mob != "":
            try:
                mob_v = int(raw_mob)
                if mob_v < 0 or mob_v > MAX_OUTBOX_BATCHES:
                    err(f"Max outbox batches must be between 0 and {MAX_OUTBOX_BATCHES}", nid)
            except (TypeError, ValueError):
                err("Max outbox batches must be a whole number", nid)

        raw_bp = data.get("backpressureMode")
        if raw_bp is not None and str(raw_bp).strip().lower() not in BACKPRESSURE_MODES:
            err("Backpressure mode must be 'outbox' or 'strict_wait'", nid)

        raw_to = data.get("batchItemTimeoutMinutes")
        if raw_to is not None and raw_to != "":
            try:
                if float(raw_to) < 0:
                    err("Batch item timeout cannot be negative", nid)
            except (TypeError, ValueError):
                err("Batch item timeout must be numeric", nid)

        if ntype in {"send_gmail", "send_smtp"}:
            acc_ids = extract_node_account_ids(data)
            if not acc_ids:
                err("Select at least one email sender account", nid)
            else:
                for acc_id in acc_ids:
                    if acc_id not in owned_accounts:
                        err("A selected email account no longer exists", nid)
                        break
                    provider = owned_accounts[acc_id]
                    if ntype == "send_gmail" and provider not in {"gmail_oauth", "gmail_smtp"}:
                        err(
                            "Send Gmail node requires Gmail OAuth or Gmail App Password accounts",
                            nid,
                        )
                        break
                    if ntype == "send_smtp" and provider not in {"smtp_imap", "gmail_smtp"}:
                        err("Send SMTP node requires SMTP/IMAP accounts", nid)
                        break

            if not str(data.get("subject") or "").strip():
                err("Email subject cannot be empty", nid)
            if not str(data.get("bodyText") or "").strip() and not str(
                data.get("bodyHtml") or ""
            ).strip():
                err("Email body cannot be empty", nid)

        elif ntype == "delay":
            wait_window = bool(data.get("waitForSendWindow"))
            amount = data.get("amount")
            unit = str(data.get("unit") or "hours").lower()
            if unit not in DELAY_UNITS:
                err(f"Invalid delay unit '{unit}'", nid)
            elif not wait_window and (amount is None or float(amount) <= 0):
                err("Delay duration must be greater than 0", nid)
            elif amount is not None and float(amount) < 0:
                err("Delay duration cannot be negative", nid)

            j_min = float(data.get("jitterMinMinutes") or 0)
            j_max = float(data.get("jitterMaxMinutes") or 0)
            if j_min < 0 or j_max < 0 or j_max < j_min:
                err("Delay jitter range must be non-negative with max >= min", nid)

        elif ntype == "condition":
            rule_type = str(data.get("ruleType") or "")
            if rule_type not in CONDITION_RULE_TYPES:
                err("Select a valid condition rule", nid)
            if rule_type in FIELD_REQUIRED_RULES and not str(data.get("field") or "").strip():
                err("Choose a lead field for this condition", nid)
            if rule_type in VALUE_REQUIRED_RULES and not str(data.get("value") or "").strip():
                err("Enter a value to match for this condition", nid)
            if not next_node_id(outgoing, nid, "true") and not next_node_id(
                outgoing, nid, "false"
            ):
                warn("Condition node has no outgoing True/False branches", nid)

        elif ntype == "ab_split":
            pct = data.get("variantAPercent", 50)
            try:
                pct_num = int(pct)
            except (TypeError, ValueError):
                pct_num = -1
            if pct_num < 1 or pct_num > 99:
                err("Variant A split percentage must be between 1 and 99", nid)
            if not next_node_id(outgoing, nid, "a") or not next_node_id(outgoing, nid, "b"):
                warn("Connect both Variant A and Variant B branches", nid)

        elif ntype == "webhook":
            url = str(data.get("url") or "").strip()
            if not url or not url.lower().startswith(("https://", "http://")):
                err("Webhook URL must start with https:// or http://", nid)
            method = str(data.get("method") or "POST").upper()
            if method not in {"POST", "PUT", "PATCH"}:
                err("Webhook method must be POST, PUT, or PATCH", nid)

        elif ntype == "move_to_lead_set":
            if not str(data.get("targetLeadSetId") or "").strip():
                err("Select a target Lead Set to move or copy leads into", nid)

        elif ntype == "ai_qualifier":
            if not str(data.get("criteria") or "").strip():
                err("Enter qualification criteria for the AI Qualifier node", nid)

        elif ntype == "update_lead":
            status_val = data.get("setStatus")
            add_tags = data.get("addTags") or []
            remove_tags = data.get("removeTags") or []
            suppress = data.get("setSuppressed")
            if not status_val and not add_tags and not remove_tags and suppress is None:
                warn("Update Lead node does not change status, tags, or suppression", nid)

    if _has_zero_delay_cycle(nodes_by_id, outgoing):
        err("Cycle detected without a Delay node (could cause an infinite loop)")

    if len(starts) == 1:
        start_id = str(starts[0]["id"])
        reachable: set[str] = {start_id}
        queue: deque[str] = deque([start_id])
        while queue:
            curr = queue.popleft()
            for edge in outgoing.get(curr, []):
                nxt = str(edge["target"])
                if nxt not in reachable:
                    reachable.add(nxt)
                    queue.append(nxt)
        for nid in nodes_by_id:
            if nid not in reachable:
                warn("Node is not reachable from Start", nid)
        if not any(nodes_by_id[nid].get("type") == "stop" for nid in reachable):
            warn("Consider adding a Stop / End node to clearly terminate the sequence")

    return {"valid": len(errors) == 0, "errors": errors, "warnings": warnings}
