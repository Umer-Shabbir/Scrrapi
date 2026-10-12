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
    ALLOWED_LEAD_CONDITION_FIELDS,
    CONDITION_RULE_TYPES,
    FIELD_REQUIRED_RULES,
    NUMERIC_VALUE_RULES,
    VALUE_REQUIRED_RULES,
)

NODE_TYPES = (
    "start",
    "schedule_trigger",
    "send_gmail",
    "send_smtp",
    "send_whatsapp",
    "social_dm",
    "delay",
    "condition",
    "ab_split",
    "webhook",
    "update_lead",
    "lead_score_op",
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
    "sheets_append",
    "facebook_scraper",
    "instagram_scraper",
    "linkedin_scraper",
)

ENTRY_NODE_TYPES = frozenset({"start", "schedule_trigger"})
VALID_SCHEDULE_FILTER_RULES = frozenset(
    {
        "all",
        "missing_ssl",
        "missing_email",
        "missing_phone",
        "is_unclaimed",
        "has_whatsapp",
        "has_tag",
        "not_has_tag",
        "status_equals",
        "score_lte",
        "score_gte",
    }
)
SCHEDULE_FILTER_REQUIRED_VALUE_RULES = frozenset({"has_tag", "not_has_tag", "status_equals"})
SCHEDULE_FILTER_NUMERIC_RULES = frozenset({"score_lte", "score_gte"})
MIN_SCHEDULE_BATCH_LIMIT = 1
MAX_SCHEDULE_BATCH_LIMIT = 10_000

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


MAX_LEAD_TAGS_LENGTH = 500


def normalize_tag_list(raw: Any) -> list[str]:
    """Normalize a tag list (or comma-separated string) with case-insensitive dedupe."""
    if raw is None:
        return []
    candidates: list[str] = []
    if isinstance(raw, str):
        candidates.extend(raw.split(","))
    elif isinstance(raw, (list, tuple, set)):
        for item in raw:
            if item is None:
                continue
            candidates.extend(str(item).split(","))
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in candidates:
        cleaned = " ".join(part.split()).strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            out.append(cleaned)
            seen.add(key)
    return out


def apply_lead_tag_updates(
    existing: str | None,
    add_tags: list[str],
    remove_tags: list[str],
    *,
    max_len: int = MAX_LEAD_TAGS_LENGTH,
) -> tuple[str | None, list[str], list[str], list[str]]:
    """Apply removals then additions to a CSV tag string within `max_len`.

    Returns `(new_csv, actually_added, actually_removed, dropped_for_cap)`.
    """
    curr_tags = normalize_tag_list(existing)
    remove_lower = {t.lower() for t in remove_tags}

    actually_removed: list[str] = []
    updated: list[str] = []
    for tag in curr_tags:
        if tag.lower() in remove_lower:
            actually_removed.append(tag)
        else:
            updated.append(tag)

    seen_lower = {t.lower() for t in updated}
    actually_added: list[str] = []
    for tag in add_tags:
        if tag.lower() not in seen_lower:
            updated.append(tag)
            seen_lower.add(tag.lower())
            actually_added.append(tag)

    # Enforce Result.tags String(500) cap on whole-tag boundaries (never slice mid-tag).
    fitted: list[str] = []
    dropped: list[str] = []
    total_len = 0
    for tag in updated:
        sep = 2 if fitted else 0  # ", "
        if total_len + sep + len(tag) <= max_len:
            fitted.append(tag)
            total_len += sep + len(tag)
        else:
            dropped.append(tag)

    if dropped:
        dropped_lower = {t.lower() for t in dropped}
        actually_added = [t for t in actually_added if t.lower() not in dropped_lower]

    return (", ".join(fitted) or None), actually_added, actually_removed, dropped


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
    owned_social_accounts: dict[str, str] | None = None,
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

    starts = [n for n in nodes if n.get("type") == "start"]
    sched_triggers = [n for n in nodes if n.get("type") == "schedule_trigger"]
    entry_nodes = starts + sched_triggers
    if len(entry_nodes) == 0:
        err("Workflow must include at least one Start or Schedule Trigger node")
    elif len(starts) > 1:
        err("Workflow can only have one Start node", str(starts[1].get("id")))

    all_sched_have_set = bool(sched_triggers) and all(
        str((n.get("data") or {}).get("leadSetId") or "").strip() for n in sched_triggers
    )
    if not has_lead_set and (starts or not all_sched_have_set):
        err("Assign a Lead Set before activating this automation")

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

        # Per-node batching & post-batch delay validation (worker nodes only;
        # `start` and `schedule_trigger` are pure entry pools and `stop` is a terminal sink).
        if ntype not in {"start", "schedule_trigger", "stop"}:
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
                        err(
                            "Send SMTP node requires SMTP/IMAP or Gmail App Password accounts",
                            nid,
                        )
                        break

            if not str(data.get("subject") or "").strip():
                err("Email subject cannot be empty", nid)
            if not str(data.get("bodyText") or "").strip() and not str(
                data.get("bodyHtml") or ""
            ).strip():
                err("Email body cannot be empty", nid)
            if (
                ntype in {"send_gmail", "send_smtp"}
                and data.get("replyInThread")
                and len(acc_ids) > 1
            ):
                warn(
                    "Reply in thread with multiple sender accounts may start a new thread if "
                    "the original sender hits its daily cap or is paused",
                    nid,
                )

        elif ntype == "delay":
            wait_window = bool(data.get("waitForSendWindow"))
            amount_raw = data.get("amount")
            unit = str(data.get("unit") or "hours").lower()
            if unit not in DELAY_UNITS:
                err(f"Invalid delay unit '{unit}'", nid)
            else:
                try:
                    amt_val = (
                        float(amount_raw)
                        if amount_raw is not None and amount_raw != ""
                        else 0.0
                    )
                    if not wait_window and (amount_raw is None or amount_raw == "" or amt_val <= 0):
                        err("Delay duration must be greater than 0", nid)
                    elif amt_val < 0:
                        err("Delay duration cannot be negative", nid)
                except (TypeError, ValueError):
                    err("Delay duration must be a number", nid)

            try:
                j_min = float(data.get("jitterMinMinutes") or 0)
                j_max = float(data.get("jitterMaxMinutes") or 0)
                if j_min < 0 or j_max < 0 or j_max < j_min:
                    err("Delay jitter range must be non-negative with max >= min", nid)
            except (TypeError, ValueError):
                err("Delay jitter range must be numeric", nid)

        elif ntype == "condition":
            rule_type = str(data.get("ruleType") or "")
            if rule_type not in CONDITION_RULE_TYPES:
                err("Select a valid condition rule", nid)
            if rule_type in FIELD_REQUIRED_RULES:
                fld = str(data.get("field") or "").strip()
                if not fld:
                    err("Choose a lead field for this condition", nid)
                elif fld not in ALLOWED_LEAD_CONDITION_FIELDS:
                    err(f"Unsupported lead field '{fld}'", nid)
            val_raw = str(data.get("value") or "").strip()
            if rule_type in VALUE_REQUIRED_RULES and not val_raw:
                err("Enter a value to match for this condition", nid)
            if rule_type in NUMERIC_VALUE_RULES and val_raw:
                try:
                    float(val_raw)
                except ValueError:
                    err(f"Condition value '{val_raw}' must be a number", nid)
            raw_wh = data.get("waitForReplyHours")
            if raw_wh is not None and raw_wh != "":
                try:
                    if float(raw_wh) < 0:
                        err("Wait for reply hours cannot be negative", nid)
                except (TypeError, ValueError):
                    err("Wait for reply hours must be a number", nid)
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
            import json as _json

            from app.marketing.webhook import (
                ALLOWED_WEBHOOK_SAVE_FIELDS,
                MAX_WEBHOOK_TIMEOUT_SECONDS,
                MIN_WEBHOOK_TIMEOUT_SECONDS,
                VALID_WEBHOOK_METHODS,
                parse_webhook_headers,
                validate_webhook_url,
            )

            _, url_err = validate_webhook_url(data.get("url"), resolve_dns=False)
            if url_err:
                err(url_err, nid)
            method = str(data.get("method") or "POST").strip().upper()
            if method not in VALID_WEBHOOK_METHODS:
                err("Webhook method must be POST, PUT, or PATCH", nid)
            _, hdr_err = parse_webhook_headers(data.get("headersJson"))
            if hdr_err:
                err(hdr_err, nid)
            raw_body = str(data.get("bodyJson") or "").strip()
            if raw_body and raw_body[0] in "{[":
                try:
                    _json.loads(raw_body)
                except _json.JSONDecodeError:
                    err("Webhook bodyJson is not valid JSON", nid)
            raw_to = data.get("timeoutSeconds")
            if raw_to is not None and raw_to != "":
                try:
                    to_val = float(raw_to)
                    if to_val < MIN_WEBHOOK_TIMEOUT_SECONDS or to_val > MAX_WEBHOOK_TIMEOUT_SECONDS:
                        err(
                            f"Webhook timeout must be between "
                            f"{int(MIN_WEBHOOK_TIMEOUT_SECONDS)} and "
                            f"{int(MAX_WEBHOOK_TIMEOUT_SECONDS)} seconds",
                            nid,
                        )
                except (TypeError, ValueError):
                    err("Webhook timeout must be a number", nid)
            resp_map = data.get("saveResponseFields")
            if resp_map is not None:
                if not isinstance(resp_map, dict):
                    err("saveResponseFields must be a JSON object", nid)
                else:
                    bad_fields = [
                        str(k) for k in resp_map if k not in ALLOWED_WEBHOOK_SAVE_FIELDS
                    ]
                    if bad_fields:
                        warn(
                            f"Unsupported saveResponseFields keys ignored: {', '.join(bad_fields)}",
                            nid,
                        )

        elif ntype == "deep_crawl":
            raw_mp = data.get("maxPages")
            if raw_mp is not None and raw_mp != "":
                try:
                    mp_val = int(raw_mp)
                    if mp_val < 1 or mp_val > 50:
                        err("Max pages must be between 1 and 50", nid)
                except (TypeError, ValueError):
                    err("Max pages must be a whole number", nid)

        elif ntype == "registry_lookup":
            from app.marketing.enrichment.registries import VALID_REGISTRY_MODES

            reg_mode = str(data.get("registry") or "auto").strip().lower()
            if reg_mode not in VALID_REGISTRY_MODES:
                err(f"Invalid registry mode '{reg_mode}'", nid)

        elif ntype == "xray_lookup":
            from app.marketing.enrichment.xray_search import VALID_XRAY_PROVIDERS

            xp = str(data.get("provider") or "auto").strip().lower()
            if xp not in VALID_XRAY_PROVIDERS:
                err(f"Invalid X-Ray provider '{xp}'", nid)

        elif ntype == "pattern_verify":
            from app.marketing.enrichment.pattern_verify import VALID_VERIFY_PROVIDERS

            vp = str(data.get("provider") or "auto").strip().lower()
            if vp not in VALID_VERIFY_PROVIDERS:
                err(f"Invalid verification provider '{vp}'", nid)
            raw_mc = data.get("maxCandidates")
            if raw_mc is not None and raw_mc != "":
                try:
                    mc_val = int(raw_mc)
                    if mc_val < 1 or mc_val > 7:
                        err("Max patterns to check must be between 1 and 7", nid)
                except (TypeError, ValueError):
                    err("Max patterns to check must be a whole number", nid)

        elif ntype == "waterfall_enrich":
            from app.scraping.common.waterfall.engine import DEFAULT_PROVIDER_ORDER

            raw_provs = data.get("providers")
            if raw_provs is not None:
                if not isinstance(raw_provs, list):
                    err("Waterfall providers must be a list", nid)
                else:
                    invalid = [
                        str(p)
                        for p in raw_provs
                        if str(p).strip().lower() not in DEFAULT_PROVIDER_ORDER
                    ]
                    if invalid:
                        err(f"Unknown waterfall provider(s): {', '.join(invalid)}", nid)
                    elif len(raw_provs) == 0:
                        warn("No waterfall providers selected — node will skip every lead", nid)

        elif ntype == "site_audit":
            raw_ms = data.get("slowThresholdMs")
            if raw_ms is not None and raw_ms != "":
                try:
                    ms_val = int(raw_ms)
                    if ms_val < 500 or ms_val > 15_000:
                        err("Slow load threshold must be between 500 and 15000 ms", nid)
                except (TypeError, ValueError):
                    err("Slow load threshold must be a whole number", nid)

        elif ntype == "check_generic_email":
            if not next_node_id(outgoing, nid, "generic") and not next_node_id(
                outgoing, nid, "personal"
            ):
                warn("Check Generic node has no outgoing Generic/Personal branches", nid)

        elif ntype == "verify_email_mx":
            if not next_node_id(outgoing, nid, "valid") and not next_node_id(
                outgoing, nid, "invalid"
            ):
                warn("Verify Email MX node has no outgoing Valid/Invalid branches", nid)

        elif ntype == "move_to_lead_set":
            import uuid as _uuid

            target_raw = str(data.get("targetLeadSetId") or "").strip()
            if not target_raw:
                err("Select a target Lead Set to move or copy leads into", nid)
            else:
                try:
                    _uuid.UUID(target_raw)
                except ValueError:
                    err("Invalid target Lead Set ID", nid)

        elif ntype == "push_crm":
            from app.export.crm import VALID_CRM_PROVIDERS

            crm_prov = str(data.get("provider") or "hubspot").strip().lower()
            if crm_prov not in VALID_CRM_PROVIDERS:
                err(f"Unsupported CRM provider '{crm_prov}'", nid)

        elif ntype == "ai_qualifier":
            from app.ai.icebreaker import ALLOWED_ICEBREAKER_MODELS

            if not str(data.get("criteria") or "").strip():
                err("Enter qualification criteria for the AI Qualifier node", nid)
            raw_model = str(data.get("model") or "").strip()
            if raw_model and raw_model not in ALLOWED_ICEBREAKER_MODELS:
                err(f"Invalid AI model '{raw_model}'", nid)
            if not next_node_id(outgoing, nid, "qualified") and not next_node_id(
                outgoing, nid, "disqualified"
            ):
                warn("AI Qualifier node has no outgoing Fit/No-Fit branches", nid)

        elif ntype == "ai_icebreaker":
            from app.ai.icebreaker import ALLOWED_ICEBREAKER_MODELS, ALLOWED_TONES

            raw_model = str(data.get("model") or "").strip()
            if raw_model and raw_model not in ALLOWED_ICEBREAKER_MODELS:
                err(f"Invalid AI model '{raw_model}'", nid)
            raw_tone = str(data.get("tone") or "").strip().lower()
            if raw_tone and raw_tone not in ALLOWED_TONES:
                err(f"Invalid icebreaker tone '{raw_tone}'", nid)

        elif ntype == "stop":
            if outgoing.get(nid):
                err("Stop / End node cannot have outgoing connections", nid)

        elif ntype == "schedule_trigger":
            import math
            import uuid as _uuid
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

            from croniter import croniter

            from app.db.models.result import LEAD_STATUSES

            cron_expr = str(data.get("cronExpression") or "").strip()
            if not cron_expr:
                err("Schedule Trigger requires a 5-field cron expression", nid)
            elif len(cron_expr.split()) != 5 or not croniter.is_valid(cron_expr):
                err(f"Invalid 5-field cron expression '{cron_expr}'", nid)

            tz_raw = str(data.get("timezone") or "").strip()
            if tz_raw:
                try:
                    ZoneInfo(tz_raw)
                except (ZoneInfoNotFoundError, ValueError):
                    err(f"Unknown timezone '{tz_raw}'", nid)

            raw_ls = str(data.get("leadSetId") or "").strip()
            if raw_ls:
                try:
                    _uuid.UUID(raw_ls)
                except ValueError:
                    err("Schedule Trigger leadSetId is not a valid UUID", nid)

            flt_rule = str(data.get("filterRule") or "all").strip().lower()
            if flt_rule not in VALID_SCHEDULE_FILTER_RULES:
                err(f"Invalid schedule filter rule '{flt_rule}'", nid)
            else:
                flt_val = str(data.get("filterValue") or "").strip()
                if flt_rule in SCHEDULE_FILTER_REQUIRED_VALUE_RULES and not flt_val:
                    err(f"Filter rule '{flt_rule}' requires a filter value", nid)
                elif flt_rule == "status_equals" and flt_val.lower() not in LEAD_STATUSES:
                    err(
                        f"Invalid status filter '{flt_val}' "
                        f"(expected {', '.join(LEAD_STATUSES)})",
                        nid,
                    )
                elif flt_rule in SCHEDULE_FILTER_NUMERIC_RULES and flt_val:
                    try:
                        score_v = float(flt_val)
                        if not math.isfinite(score_v):
                            err(f"Filter rule '{flt_rule}' value must be a finite number", nid)
                    except ValueError:
                        err(f"Filter rule '{flt_rule}' value must be a number", nid)

            raw_bl = data.get("batchLimit")
            if raw_bl is not None and raw_bl != "":
                try:
                    bl_val = int(raw_bl)
                    if bl_val < MIN_SCHEDULE_BATCH_LIMIT or bl_val > MAX_SCHEDULE_BATCH_LIMIT:
                        err(
                            f"Batch limit must be between {MIN_SCHEDULE_BATCH_LIMIT} "
                            f"and {MAX_SCHEDULE_BATCH_LIMIT}",
                            nid,
                        )
                except (TypeError, ValueError):
                    err("Batch limit must be a whole number", nid)

            if any(str(e.get("target")) == nid for e in edges):
                warn("Schedule Trigger is an entry node and should not have incoming edges", nid)
            if not outgoing.get(nid):
                warn("Schedule Trigger has no outgoing connections", nid)

        elif ntype == "send_whatsapp":
            import re as _re

            wa_prov = str(data.get("provider") or "auto").strip().lower()
            if wa_prov not in {"auto", "meta", "twilio"}:
                err(f"Unsupported WhatsApp provider '{wa_prov}'", nid)
            msg_mode = str(data.get("messageMode") or "text").strip().lower()
            if msg_mode not in {"text", "template"}:
                err("WhatsApp messageMode must be 'text' or 'template'", nid)
            if msg_mode == "template":
                if not str(data.get("templateName") or data.get("contentSid") or "").strip():
                    err("Template name (or Twilio Content SID) is required in template mode", nid)
                tpl_lang = str(data.get("templateLang") or "en_US").strip()
                lang_ok = bool(_re.fullmatch(r"[A-Za-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})?", tpl_lang))
                if wa_prov != "twilio" and not lang_ok:
                    err(f"Invalid WhatsApp template language code '{tpl_lang}'", nid)
            else:
                body_str = str(data.get("bodyText") or "").strip()
                if not body_str:
                    err("WhatsApp message text cannot be empty", nid)
                elif wa_prov in {"twilio", "auto"} and len(body_str) > 1600:
                    warn(
                        "WhatsApp body exceeds Twilio's 1600-character limit and will be truncated",
                        nid,
                    )
                elif wa_prov == "meta" and len(body_str) > 4096:
                    warn(
                        "WhatsApp body exceeds Meta's 4096-character limit and will be truncated",
                        nid,
                    )

        elif ntype == "social_dm":
            dm_mode = str(data.get("dmMode") or "api_with_task_fallback").strip().lower()
            if dm_mode not in {"task", "api", "api_with_task_fallback"}:
                err("Social DM mode must be 'task', 'api', or 'api_with_task_fallback'", nid)
            plat = str(data.get("platform") or "auto").strip().lower()
            if plat not in {"auto", "linkedin", "instagram", "facebook", "twitter"}:
                err(f"Unsupported social platform '{plat}'", nid)
            dm_prov = str(data.get("provider") or "auto").strip().lower()
            if dm_prov not in {"auto", "unipile", "heyreach"}:
                err(f"Unsupported Social DM provider '{dm_prov}'", nid)
            if (
                dm_mode != "task"
                and dm_prov == "heyreach"
                and plat in {"instagram", "facebook", "twitter"}
            ):
                err(f"HeyReach only supports LinkedIn (cannot target '{plat}')", nid)
            msg_str = str(data.get("messageText") or "").strip()
            if not msg_str:
                err("Social DM / follow-up message script cannot be empty", nid)
            elif dm_mode != "task" and dm_prov == "heyreach" and len(msg_str) > 1500:
                warn("Message exceeds HeyReach's 1500-char limit and will be truncated", nid)
            elif dm_mode != "task" and len(msg_str) > 2000:
                warn("Message exceeds Unipile's 2000-char limit and will be truncated", nid)
            raw_due = data.get("dueInDays")
            if raw_due is not None and str(raw_due).strip() != "":
                try:
                    due_v = int(raw_due)
                    if due_v < 0 or due_v > 365:
                        err("Task due days must be between 0 and 365", nid)
                except (TypeError, ValueError):
                    err("Task due days must be a whole number", nid)

        elif ntype == "sheets_append":
            from app.marketing.sheets_append import extract_spreadsheet_id, parse_column_mapping

            sh_prov = str(data.get("provider") or "google_sheets").strip().lower()
            if sh_prov not in {"google_sheets", "airtable"}:
                err(f"Unsupported Sheets/Airtable provider '{sh_prov}'", nid)
            if sh_prov == "google_sheets":
                if not extract_spreadsheet_id(data.get("spreadsheetId")):
                    err("Enter a valid Google Spreadsheet ID or URL", nid)
            else:
                base_id = str(data.get("airtableBaseId") or "").strip()
                if not base_id or "/" in base_id or " " in base_id:
                    err("Enter a valid Airtable Base ID", nid)
                if not str(data.get("airtableTableName") or "").strip():
                    err("Airtable Table Name is required", nid)

            cols = parse_column_mapping(data.get("columnMapping"))
            hdrs_low = [h.strip().lower() for h, _ in cols]
            dupes = sorted({h for h in hdrs_low if hdrs_low.count(h) > 1})
            if dupes:
                warn(f"Duplicate column header(s): {', '.join(dupes)}", nid)
            dedupe_field = str(data.get("dedupeByField") or "none").strip().lower()
            if dedupe_field != "none" and dedupe_field not in hdrs_low:
                warn(
                    f"Dedupe column '{dedupe_field}' is not in Column Mapping "
                    "(deduplication will be skipped)",
                    nid,
                )

        elif ntype == "lead_score_op":
            import math as _math

            from app.marketing.score_ops import VALID_SCORE_OPS

            op = str(data.get("operation") or "add").strip().lower()
            if op not in VALID_SCORE_OPS:
                err(f"Invalid score operation '{op}'", nid)
            if op in {"add", "subtract", "set_delta"}:
                try:
                    pts_f = float(data.get("points", 0))
                    if not _math.isfinite(pts_f):
                        err("Score points must be a finite number", nid)
                    else:
                        pts = int(round(pts_f))
                        if pts < -100 or pts > 100:
                            err("Score points must be between -100 and 100", nid)
                        elif op in {"add", "subtract"} and pts == 0:
                            warn("Score adjustment of 0 points will be a no-op", nid)
                        elif op in {"add", "subtract"} and pts < 0:
                            warn(
                                f"Negative points ({pts}) with '{op}' uses absolute value "
                                f"({abs(pts)})",
                                nid,
                            )
                except (TypeError, ValueError, OverflowError):
                    err("Score points must be a number", nid)

        elif ntype == "update_lead":
            from app.db.models.result import LEAD_STATUSES

            raw_status = str(data.get("setStatus") or "").strip().lower()
            if raw_status and raw_status not in LEAD_STATUSES:
                err(
                    f"Invalid lead status '{raw_status}' "
                    f"(expected {', '.join(LEAD_STATUSES)})",
                    nid,
                )
            add_tags = normalize_tag_list(data.get("addTags"))
            remove_tags = normalize_tag_list(data.get("removeTags"))
            overlap = sorted({t.lower() for t in add_tags} & {t.lower() for t in remove_tags})
            if overlap:
                warn(
                    f"Tag(s) listed in both Add and Remove (Add wins): {', '.join(overlap)}",
                    nid,
                )
            suppress = data.get("setSuppressed")
            if suppress is not None and not isinstance(suppress, bool):
                err("setSuppressed must be true, false, or null", nid)
            if not raw_status and not add_tags and not remove_tags and suppress is None:
                warn("Update Lead node does not change status, tags, or suppression", nid)

        elif ntype in {"facebook_scraper", "instagram_scraper", "linkedin_scraper"}:
            from app.marketing.social_scrapers import (
                NODE_TYPE_TO_PLATFORM,
                extract_social_node_account_ids,
            )

            expected_plat = NODE_TYPE_TO_PLATFORM[ntype]
            plat_label = expected_plat.capitalize()
            soc_ids = extract_social_node_account_ids(data)
            if not soc_ids:
                err(f"Select at least one {plat_label} account", nid)
            elif owned_social_accounts is not None:
                for sid in soc_ids:
                    if sid not in owned_social_accounts:
                        err(f"A selected {plat_label} account no longer exists", nid)
                        break
                    if owned_social_accounts[sid] != expected_plat:
                        err(
                            f"Selected account does not match {plat_label} platform",
                            nid,
                        )
                        break
            raw_skip = data.get("skipIfScrapedWithinDays")
            if raw_skip is not None and raw_skip != "":
                try:
                    skip_v = int(raw_skip)
                    if skip_v < 0 or skip_v > 365:
                        err("Skip-if-scraped window must be between 0 and 365 days", nid)
                except (TypeError, ValueError):
                    err("Skip-if-scraped window must be a whole number", nid)
            on_err = str(data.get("onSessionError") or "pause_wait").strip().lower()
            if on_err not in {"pause_wait", "skip"}:
                err("Session error policy must be 'pause_wait' or 'skip'", nid)

    if _has_zero_delay_cycle(nodes_by_id, outgoing):
        err("Cycle detected without a Delay node (could cause an infinite loop)")

    if entry_nodes:
        entry_ids = [str(n["id"]) for n in entry_nodes]
        reachable: set[str] = set(entry_ids)
        queue: deque[str] = deque(entry_ids)
        while queue:
            curr = queue.popleft()
            for edge in outgoing.get(curr, []):
                nxt = str(edge["target"])
                if nxt not in reachable:
                    reachable.add(nxt)
                    queue.append(nxt)
        for nid in nodes_by_id:
            if nid not in reachable:
                warn("Node is not reachable from a Start or Schedule Trigger", nid)
        if not any(nodes_by_id[nid].get("type") == "stop" for nid in reachable):
            warn("Consider adding a Stop / End node to clearly terminate the sequence")

    return {"valid": len(errors) == 0, "errors": errors, "warnings": warnings}
