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
from app.marketing.engine import _load_suppression_entries, evaluate_condition, next_window_start
from app.marketing.enrichment.data_clean import preview_clean_data
from app.marketing.enrichment.pattern_verify import (
    generate_email_patterns,
    normalize_corporate_domain,
)
from app.marketing.enrichment.registries import choose_registry
from app.marketing.enrichment.runner import ENRICHMENT_NODE_TYPES
from app.marketing.enrichment.xray_search import build_xray_query
from app.marketing.graph import extract_node_account_ids, index_graph, next_node_id
from app.marketing.time_utils import utc_now
from app.marketing.tokens import build_lead_context, extract_primary_email, render_template
from app.scraping.common.email_verify import is_disposable_email_domain
from app.scraping.common.generic_email import find_personal_email, is_generic_email
from app.scraping.common.suppression import result_is_suppressed
from app.scraping.common.website_finder import is_directory_url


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
        start_node = next(
            (n for n in nodes_by_id.values() if n.get("type") == "schedule_trigger"),
            None,
        )
    if start_node is None:
        return {
            "ok": False,
            "error": "Workflow has no Start or Schedule Trigger node",
            "trace": [],
        }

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

        if ntype in {"start", "schedule_trigger"}:
            if ntype == "schedule_trigger":
                from app.marketing.engine import _lead_matches_schedule_filter

                flt_rule = str(data.get("filterRule") or "all")
                flt_val = str(data.get("filterValue") or "")
                cron_expr = str(data.get("cronExpression") or "").strip() or "unset"
                matched = _lead_matches_schedule_filter(
                    result, flt_rule, flt_val, score_weights
                )
                if not matched:
                    trace.append(
                        {
                            "nodeId": cursor,
                            "nodeType": ntype,
                            "label": label,
                            "action": "skipped",
                            "summary": (
                                f"Would skip: lead does not match schedule filter "
                                f"({flt_rule}{' ' + flt_val if flt_val else ''})."
                            ),
                            "simulatedAt": sim_time.isoformat() + "Z",
                        }
                    )
                    break
                summary = (
                    f"Schedule ({cron_expr}) matches filter '{flt_rule}' — "
                    f"enrolls {result.name or 'lead'} ({primary_email or 'no email'})"
                )
            else:
                summary = f"Enrolls {result.name or 'lead'} ({primary_email or 'no email'})"
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "entered",
                    "summary": summary,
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
            if not body.strip() and str(data.get("bodyHtml") or "").strip():
                body = "(HTML-only email; plain-text fallback will be generated on send)"
            if not acc_ids:
                trace.append(
                    {
                        "nodeId": cursor,
                        "nodeType": ntype,
                        "label": label,
                        "action": "skipped",
                        "summary": "Would fail: no sender account configured.",
                        "simulatedAt": sim_time.isoformat() + "Z",
                    }
                )
                break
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
            provider_note = ""
            if account is not None:
                allowed_providers = (
                    {"gmail_oauth", "gmail_smtp"}
                    if ntype == "send_gmail"
                    else {"smtp_imap", "gmail_smtp"}
                )
                if account.provider not in allowed_providers:
                    provider_note = f" [warning: incompatible provider '{account.provider}']"
                elif account.status != "connected":
                    provider_note = f" [warning: account status is '{account.status}']"
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "would_send",
                    "summary": (
                        f"Would send to {primary_email}"
                        + (f" via pool of {len(acc_ids)} account(s)" if len(acc_ids) > 1 else "")
                        + provider_note
                    ),
                    "subject": subj,
                    "bodyText": body,
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "send_whatsapp":
            from app.marketing.whatsapp import extract_whatsapp_phone

            wa_phone, wa_src = extract_whatsapp_phone(
                result,
                fallback_mobile=data.get("fallbackMobile") is not False,
                fallback_phone=data.get("fallbackPhone") is not False,
            )
            wa_prov = str(data.get("provider") or "auto").strip().lower()
            msg_mode = str(data.get("messageMode") or "text").strip().lower()
            if not wa_phone:
                wa_action = "skipped"
                wa_summary = "Would skip WhatsApp: no valid phone or WhatsApp link on lead."
            elif msg_mode == "template":
                tpl_name = str(data.get("templateName") or data.get("contentSid") or "").strip()
                wa_action = "would_send"
                wa_summary = (
                    f"Would send WhatsApp template '{tpl_name or 'unset'}' to {wa_phone} "
                    f"via {wa_prov} ({wa_src})"
                )
            else:
                ctx = build_lead_context(result)
                rendered_wa = render_template(
                    str(data.get("bodyText") or ""), ctx, spintax_seed=str(result.id)
                )
                wa_action = "would_send"
                wa_summary = (
                    f"Would send WhatsApp to {wa_phone} via {wa_prov} ({wa_src}): "
                    f"{rendered_wa[:80]}"
                )
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": wa_action,
                    "summary": wa_summary,
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "social_dm":
            from app.marketing.social_dm import resolve_social_target

            dm_mode = str(data.get("dmMode") or "api_with_task_fallback").strip().lower()
            dm_plat_pref = str(data.get("platform") or "auto").strip().lower()
            dm_plat, dm_url = resolve_social_target(result, dm_plat_pref)
            dm_plat_lbl = (dm_plat or dm_plat_pref or "social").title()
            skip_no_url = data.get("skipIfNoProfileUrl") is not False
            if not dm_url and skip_no_url and dm_mode == "api":
                dm_action = "skipped"
                dm_summary = f"Would skip Social DM: no {dm_plat_lbl} profile URL on lead."
            elif dm_mode == "task":
                dm_action = "would_task"
                dm_summary = f"Would create {dm_plat_lbl} follow-up task" + (
                    f" ({dm_url})" if dm_url else " (no URL on lead)"
                )
            else:
                dm_prov = str(data.get("provider") or "auto").strip().lower()
                dm_action = "would_send"
                dm_summary = (
                    f"Would send {dm_plat_lbl} DM via {dm_prov}"
                    + (f" to {dm_url}" if dm_url else " (no URL; fallback to manual task)")
                )
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": dm_action,
                    "summary": dm_summary,
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "lead_score_op":
            import math as _math

            from app.marketing.score_ops import VALID_SCORE_OPS
            from app.scraping.common.lead_score import lead_score

            op = str(data.get("operation") or "add").strip().lower()
            curr_score = int(lead_score(result, score_weights)["value"])
            curr_delta = int(getattr(result, "score_delta", 0) or 0)
            try:
                pts_f = float(data.get("points", 10))
                pts = max(-100, min(100, int(round(pts_f)))) if _math.isfinite(pts_f) else 0
            except (TypeError, ValueError, OverflowError):
                pts = 0
            if op not in VALID_SCORE_OPS:
                sc_summary = f"Would skip: invalid score operation '{op}'"
            elif op == "recalculate":
                sc_summary = (
                    f"Would recalculate lead score ({curr_score}/100, delta {curr_delta:+d})"
                )
            elif op == "reset_delta":
                sc_summary = f"Would reset score delta ({curr_delta:+d} → 0)"
            elif op == "set_delta":
                sc_summary = f"Would set score delta to {pts:+d} (from {curr_delta:+d})"
            elif pts == 0:
                sc_summary = f"Would skip: 0 point adjustment ({curr_score}/100)"
            else:
                signed = abs(pts) if op == "add" else -abs(pts)
                sc_summary = (
                    f"Would adjust score delta by {signed:+d} "
                    f"(from {curr_delta:+d} to {max(-200, min(200, curr_delta + signed)):+d})"
                )
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "would_score",
                    "summary": sc_summary,
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype in {"facebook_scraper", "instagram_scraper", "linkedin_scraper"}:
            from app.marketing.social_scrapers import (
                NODE_TYPE_TO_PLATFORM,
                extract_social_node_account_ids,
                validate_social_url,
            )

            plat = NODE_TYPE_TO_PLATFORM[ntype]
            target_url = validate_social_url(getattr(result, plat, None), plat)
            acc_count = len(extract_social_node_account_ids(data))
            if not target_url:
                sc_action = "skipped"
                sc_summary = f"Would skip: lead has no valid {plat.capitalize()} URL."
            elif acc_count == 0:
                sc_action = "failed"
                sc_summary = f"Would fail: no {plat.capitalize()} account selected on this node."
            else:
                sc_action = "would_scrape"
                sc_summary = (
                    f"Would open {target_url} using pool of {acc_count} "
                    f"{plat.capitalize()} account(s) (no browser launched in dry run)."
                )
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": sc_action,
                    "summary": sc_summary,
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "sheets_append":
            from app.marketing.sheets_append import parse_column_mapping

            sh_prov = str(data.get("provider") or "google_sheets").strip().lower()
            cols = parse_column_mapping(data.get("columnMapping"))
            dedupe_by = str(data.get("dedupeByField") or "none").strip()
            if sh_prov == "airtable":
                dest = f"Airtable '{str(data.get('airtableTableName') or 'table').strip()}'"
            else:
                dest = f"Google Sheets '{str(data.get('sheetTab') or 'Sheet1').strip()}'"
            dedupe_note = (
                f", dedupe by {dedupe_by}"
                + (" (update)" if data.get("updateOnDuplicate") else "")
                if dedupe_by.lower() != "none"
                else ""
            )
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "would_append",
                    "summary": f"Would append {len(cols)} col(s) to {dest}{dedupe_note}",
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "delay":
            try:
                amt = max(0.0, float(data.get("amount") or 0))
            except (TypeError, ValueError):
                amt = 0.0
            unit = str(data.get("unit") or "hours").lower()
            mult = {"minutes": 60, "hours": 3600, "days": 86400}.get(unit, 3600)
            sim_time = sim_time + timedelta(seconds=amt * mult)
            if data.get("waitForSendWindow"):
                sim_time = next_window_start(automation, sim_time)
            j_min = float(data.get("jitterMinMinutes") or 0) if data.get("jitterMinMinutes") else 0
            j_max = float(data.get("jitterMaxMinutes") or 0) if data.get("jitterMaxMinutes") else 0
            jitter_note = (
                f" (+{j_min:g}–{j_max:g}m jitter)"
                if j_max > 0 and j_max >= j_min
                else ""
            )
            win_note = " · clamped to send window" if data.get("waitForSendWindow") else ""
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "wait",
                    "summary": (
                        f"Waits {amt:g} {unit}{jitter_note}{win_note} "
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
            raw_pct = data.get("variantAPercent")
            try:
                val = int(raw_pct) if raw_pct is not None and raw_pct != "" else 50
                pct_a = max(1, min(99, val))
            except (TypeError, ValueError):
                pct_a = 50
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": f"split_{variant}",
                    "summary": (
                        f"Simulated Variant {variant.upper()} ({pct_a}% A / {100 - pct_a}% B)"
                    ),
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor, variant)
        elif ntype == "webhook":
            from app.marketing.webhook import parse_webhook_headers, validate_webhook_url

            wh_method = str(data.get("method") or "POST").strip().upper()
            wh_url, wh_err = validate_webhook_url(data.get("url"), resolve_dns=False)
            _, hdr_err = parse_webhook_headers(data.get("headersJson"))
            resp_map = data.get("saveResponseFields")
            map_count = len(resp_map) if isinstance(resp_map, dict) else 0
            if wh_err:
                wh_summary = f"Would fail: {wh_err}"
            elif hdr_err:
                wh_summary = f"Would fail: {hdr_err}"
            else:
                suffix = f" · map {map_count} field(s)" if map_count else ""
                wh_summary = f"Would {wh_method} {wh_url}{suffix}"
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "would_webhook",
                    "summary": wh_summary,
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            cursor = next_node_id(outgoing, cursor)
        elif ntype == "update_lead":
            from app.db.models.result import LEAD_STATUSES
            from app.marketing.graph import normalize_tag_list

            changes = []
            raw_status = str(data.get("setStatus") or "").strip().lower()
            if raw_status:
                if raw_status in LEAD_STATUSES:
                    changes.append(f"status={raw_status}")
                else:
                    changes.append(f"invalid status '{raw_status}'")
            add_tags = normalize_tag_list(data.get("addTags"))
            remove_tags = normalize_tag_list(data.get("removeTags"))
            if add_tags:
                changes.append(f"+tags({', '.join(add_tags)})")
            if remove_tags:
                changes.append(f"-tags({', '.join(remove_tags)})")
            if isinstance(data.get("setSuppressed"), bool):
                changes.append(f"suppressed={data['setSuppressed']}")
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
                check_mode = str(data.get("checkMode") or "any_personal").lower()
                if check_mode == "primary_only":
                    is_gen = not primary_email or is_generic_email(primary_email)
                    label_branch = "GENERIC" if is_gen else "PERSONAL"
                    summary = f"Would route primary email down {label_branch} branch"
                else:
                    personal = find_personal_email(result.email)
                    is_gen = personal is None
                    summary = (
                        "Would route down GENERIC branch (no personal email)"
                        if is_gen
                        else f"Would route down PERSONAL branch ({personal})"
                    )
                branch = "generic" if is_gen else "personal"
            elif ntype == "verify_email_mx":
                if not primary_email:
                    branch = "invalid"
                    summary = "Would route INVALID: no valid email syntax"
                else:
                    dom = primary_email.split("@", 1)[1].lower()
                    if data.get("rejectDisposable", True) and is_disposable_email_domain(dom):
                        branch = "invalid"
                        summary = f"Would route INVALID: disposable domain ({dom})"
                    else:
                        branch = "valid"
                        mode_lbl = (
                            "primary only"
                            if data.get("mxCheckMode") == "primary_only"
                            else "scan all emails"
                        )
                        summary = f"Would verify MX record for {dom} ({mode_lbl})"
            elif ntype == "tech_fingerprint":
                raw_web = (result.website or "").strip()
                if result.tech_stack and not data.get("overwrite"):
                    summary = "Would skip: tech stack already populated"
                elif not raw_web:
                    summary = "Would skip: lead has no website"
                elif is_directory_url(raw_web):
                    summary = f"Would skip: directory/social URL ({raw_web[:60]})"
                else:
                    summary = f"Would detect CMS, pixels & chat tools on {raw_web[:60]}"
            elif ntype == "site_audit":
                raw_web = (result.website or "").strip()
                if not raw_web:
                    summary = "Would tag 'no-website' (lead has no website)"
                elif is_directory_url(raw_web):
                    summary = f"Would skip: directory/social URL ({raw_web[:60]})"
                else:
                    try:
                        ms = max(500, min(15_000, int(data.get("slowThresholdMs") or 2500)))
                    except (TypeError, ValueError):
                        ms = 2500
                    summary = f"Would audit {raw_web[:60]} (slow >= {ms}ms)"
            elif ntype == "ai_icebreaker":
                if result.ai_icebreaker and not data.get("overwrite"):
                    summary = "Would skip: AI icebreaker already exists"
                else:
                    signals = [
                        label_s
                        for label_s, present in (
                            ("name", bool((result.name or "").strip())),
                            ("city", bool((result.city or "").strip())),
                            ("rating", result.rating is not None),
                            ("pain_points", bool((result.pain_points or "").strip())),
                            ("tech_stack", bool((result.tech_stack or "").strip())),
                        )
                        if present
                    ]
                    if not signals:
                        summary = "Would skip: insufficient lead context"
                    else:
                        tone = data.get("tone") or "conversational"
                        summary = (
                            f"Would generate {tone} Claude icebreaker "
                            f"using {', '.join(signals)}"
                        )
            elif ntype == "ai_qualifier":
                criteria = str(data.get("criteria") or "").strip()
                if not criteria:
                    branch = "disqualified"
                    summary = "Would route NO FIT: no qualification criteria set"
                else:
                    branch = "qualified"
                    model_lbl = "Sonnet" if "sonnet" in str(data.get("model") or "") else "Haiku"
                    summary = f"Would evaluate via {model_lbl} (simulated: FIT)"
            elif ntype == "move_to_lead_set":
                target_raw = str(data.get("targetLeadSetId") or "").strip()
                if not target_raw:
                    summary = "Would fail: no target Lead Set selected"
                elif automation.lead_set_id and target_raw == str(automation.lead_set_id):
                    summary = "Would skip: target is the same as source Lead Set"
                else:
                    verb = "move" if data.get("removeFromSource") else "copy"
                    from app.db.models.lead_set import LeadSet

                    t_name = target_raw
                    try:
                        ls_obj = db.get(LeadSet, uuid.UUID(target_raw))
                        if ls_obj is not None:
                            t_name = ls_obj.name
                    except ValueError:
                        t_name = "invalid set ID"
                    summary = f"Would {verb} lead to Lead Set '{t_name}'"
            elif ntype == "push_crm":
                prov = str(data.get("provider") or "hubspot").strip().lower()
                if prov == "ghl":
                    prov = "gohighlevel"
                tags_low = {t.strip().lower() for t in (result.tags or "").split(",") if t.strip()}
                if data.get("skipIfAlreadySynced", True) and f"crm-{prov}" in tags_low:
                    summary = f"Would skip: already synced to {prov}"
                elif not primary_email and not (result.mobile_phone or result.phone):
                    summary = f"Would sync name/company only to {prov} (no email/phone)"
                else:
                    summary = f"Would sync {result.name or primary_email} to {prov}"
            elif ntype == "clean_data":
                strip_legal = bool(data.get("stripLegalSuffixes", True))
                title_city = bool(data.get("titleCaseCity", True))
                norm_web = bool(data.get("normalizeWebsite", True))
                norm_phones = bool(data.get("normalizePhones", True))
                norm_emails = bool(data.get("normalizeEmails", True))
                if not any((strip_legal, title_city, norm_web, norm_phones, norm_emails)):
                    summary = "Would skip: no cleaning rules enabled"
                else:
                    diffs = preview_clean_data(
                        result,
                        strip_legal_suffixes=strip_legal,
                        title_case_city=title_city,
                        normalize_website=norm_web,
                        normalize_phones=norm_phones,
                        normalize_emails=norm_emails,
                    )
                    summary = (
                        f"Would normalize: {', '.join(diffs.keys())}"
                        if diffs
                        else "Would skip: fields already clean"
                    )
            elif ntype == "find_website":
                existing = (result.website or "").strip()
                overwrite = bool(data.get("overwrite"))
                replace_dir = bool(data.get("replaceDirectoryUrls", True))
                if existing and not overwrite and not (replace_dir and is_directory_url(existing)):
                    summary = f"Would verify existing website ({existing[:60]})"
                elif not (result.name or "").strip():
                    summary = "Would skip: missing business name for search"
                elif existing and is_directory_url(existing) and replace_dir:
                    summary = (
                        "Existing URL is a directory/social link — would search for official site"
                    )
                else:
                    loc = " ".join(p for p in (result.city, result.state) if p)
                    q_preview = f"{result.name} {loc}".strip()
                    fallback = (
                        " (+ Search API fallback)"
                        if data.get("useSearchApiFallback", True)
                        else ""
                    )
                    summary = f"Would search '{q_preview}'{fallback}"
            elif ntype == "deep_crawl":
                raw_web = (result.website or "").strip()
                if not raw_web:
                    summary = "Would skip: lead has no website to crawl"
                elif is_directory_url(raw_web):
                    summary = f"Would skip: directory/social URL ({raw_web[:60]})"
                else:
                    try:
                        mp = max(1, min(50, int(data.get("maxPages") or 10)))
                    except (TypeError, ValueError):
                        mp = 10
                    mode = "overwrite" if data.get("overwrite") else "fill missing"
                    summary = f"Would crawl up to {mp} page(s) on {raw_web[:60]} ({mode})"
            elif ntype == "registry_lookup":
                if result.decision_maker and not data.get("overwrite"):
                    summary = "Would skip: decision maker already populated"
                elif not (result.name or "").strip():
                    summary = "Would skip: missing business name"
                else:
                    chosen = choose_registry(
                        mode=str(data.get("registry") or "auto"),
                        country=result.country,
                        category=result.category,
                    )
                    summary = f"Would query {chosen} registry for '{result.name}'"
            elif ntype == "xray_lookup":
                if result.decision_maker and not data.get("overwrite"):
                    summary = "Would skip: decision maker already populated"
                elif not (result.name or "").strip():
                    summary = "Would skip: missing business name"
                else:
                    xq = build_xray_query(
                        result.name or "",
                        city=result.city,
                        titles=str(data.get("titles") or "").strip() or None,
                    )
                    summary = f"Would X-Ray search ({data.get('provider') or 'auto'}): {xq}"
            elif ntype == "pattern_verify":
                if data.get("onlyIfMissingOrGeneric", True) and find_personal_email(result.email):
                    summary = "Would skip: lead already has a direct email"
                else:
                    raw_dom = result.website or (
                        primary_email.split("@", 1)[1]
                        if primary_email and "@" in primary_email
                        else ""
                    )
                    corp_dom = normalize_corporate_domain(raw_dom)
                    cands = (
                        generate_email_patterns(result.decision_maker, corp_dom)
                        if corp_dom
                        else []
                    )
                    if not corp_dom:
                        summary = "Would skip: needs corporate domain (skips webmail/directory)"
                    elif not cands:
                        summary = "Would skip: missing decision-maker name"
                    else:
                        try:
                            mc = max(1, min(7, int(data.get("maxCandidates") or 5)))
                        except (TypeError, ValueError):
                            mc = 5
                        prov = data.get("provider") or "auto"
                        summary = (
                            f"Would test up to {min(mc, len(cands))} pattern(s) "
                            f"(e.g. {cands[0]}) via {prov}"
                        )
            elif ntype == "waterfall_enrich":
                if data.get("onlyIfMissingOrGeneric", True) and find_personal_email(result.email):
                    summary = "Would skip: lead already has a direct email"
                else:
                    raw_dom = result.website or (
                        primary_email.split("@", 1)[1]
                        if primary_email and "@" in primary_email
                        else ""
                    )
                    corp_dom = normalize_corporate_domain(raw_dom)
                    if not corp_dom:
                        summary = "Would skip: needs corporate domain (skips webmail/directory)"
                    else:
                        provs = data.get("providers") or [
                            "hunter",
                            "prospeo",
                            "datagma",
                            "findymail",
                        ]
                        summary = (
                            f"Would run waterfall on {corp_dom} ({', '.join(provs)})"
                            if provs
                            else "Would skip: no waterfall providers selected"
                        )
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
            clean_label = str(data.get("label") or "").strip()
            trace.append(
                {
                    "nodeId": cursor,
                    "nodeType": ntype,
                    "label": label,
                    "action": "completed",
                    "summary": (
                        f"Ends sequence ({clean_label})."
                        if clean_label and clean_label.lower() not in {"end sequence", "stop / end"}
                        else "Ends sequence."
                    ),
                    "simulatedAt": sim_time.isoformat() + "Z",
                }
            )
            break
        else:
            break

    for item in trace:
        if "batchNote" not in item:
            n_obj = nodes_by_id.get(item.get("nodeId", ""))
            if n_obj and n_obj.get("type") not in {"start", "schedule_trigger", "stop"}:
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
