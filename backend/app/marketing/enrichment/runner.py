"""Unified node execution dispatcher for all Lead Enrichment, AI, and CRM nodes."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.icebreaker import IcebreakerGenerator
from app.core.lead_identity import compute_dedupe_key
from app.core.runtime_settings import (
    get_all_waterfall_provider_keys,
    get_anthropic_api_key,
    get_waterfall_providers,
)
from app.db.models.integration import IntegrationConnection
from app.db.models.lead_set import LeadSet, LeadSetMember
from app.db.models.marketing import Automation
from app.db.models.result import (
    EMAIL_COLUMN_CHARS,
    OTHER_SOCIALS_CHARS,
    PHONE_COLUMN_CHARS,
    SOCIAL_COLUMN_CHARS,
    SOCIAL_COLUMNS,
    Result,
)
from app.export.crm import CRMSyncError, get_crm_client
from app.marketing.enrichment.ai_qualifier import qualify_lead_with_ai
from app.marketing.enrichment.data_clean import apply_clean_data
from app.marketing.enrichment.keys import get_enrichment_key
from app.marketing.enrichment.pattern_verify import infer_and_verify_email
from app.marketing.enrichment.registries import lookup_registry
from app.marketing.enrichment.site_audit import audit_website
from app.marketing.enrichment.xray_search import search_decision_maker
from app.marketing.tokens import extract_primary_email
from app.scraping.common.email_verify import has_mx_record
from app.scraping.common.generic_email import is_generic_email
from app.scraping.common.site_crawler import budget_from_settings, crawl_site
from app.scraping.common.social_miner import OTHER_KEY as OTHER_SOCIAL_KEY
from app.scraping.common.tech_fingerprint import fetch_tech_stack
from app.scraping.common.waterfall.engine import run_waterfall_cascade
from app.scraping.common.website_finder import get_website, search_website_on_startpage

ENRICHMENT_NODE_TYPES = frozenset(
    {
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
    }
)


def _run_async(coro: Any) -> Any:
    """Safely run an async enrichment coroutine from sync Celery/engine code."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _append_tags(result: Result, new_tags: list[str]) -> None:
    cleaned = [t.strip() for t in new_tags if t and t.strip()]
    if not cleaned:
        return
    curr = [t.strip() for t in (result.tags or "").split(",") if t.strip()]
    seen = {t.lower() for t in curr}
    for tag in cleaned:
        if tag.lower() not in seen:
            curr.append(tag)
            seen.add(tag.lower())
    result.tags = ", ".join(curr)[:500] or None


def _merge_csv(
    existing: str | None, additions: list[str], cap: int, *, prepend: bool = False
) -> str:
    curr = [p.strip() for p in (existing or "").split(",") if p.strip()]
    seen = {p.lower() for p in curr}
    to_add: list[str] = []
    for item in additions:
        val = (item or "").strip()
        if val and val.lower() not in seen:
            to_add.append(val)
            seen.add(val.lower())
    merged = (to_add + curr) if prepend else (curr + to_add)
    return ", ".join(merged)[:cap]


def _extract_domain(website: str | None, email: str | None = None) -> str:
    if website:
        raw = website.strip()
        if "://" not in raw:
            raw = f"https://{raw}"
        host = (urlsplit(raw).hostname or "").lower().removeprefix("www.")
        if host and "." in host:
            return host
    primary = extract_primary_email(email)
    if primary and "@" in primary:
        return primary.split("@", 1)[1].lower()
    return ""


def _primary_email_is_generic(raw_email: str | None) -> bool:
    primary = extract_primary_email(raw_email)
    if not primary:
        return True
    return is_generic_email(primary)


def execute_enrichment_node(
    db: Session,
    *,
    automation: Automation,
    result: Result,
    node_type: str,
    data: dict[str, Any],
) -> tuple[str, str, str | None]:
    """Execute one enrichment/AI/CRM/LeadSet node against `result`.

    Returns `(outcome, summary, branch_handle_or_None)`.
    """
    if node_type == "find_website":
        if result.website and not data.get("overwrite"):
            verified = _run_async(get_website(result.website))
            if verified:
                result.website = verified[:500]
                return "enriched", f"Verified website {verified}", None
        location = " ".join(p for p in (result.city, result.state) if p)
        found = _run_async(search_website_on_startpage(result.name or "", location))
        if found:
            result.website = found[:500]
            return "enriched", f"Found website {found}", None
        return "skipped", "No website found", None

    if node_type == "deep_crawl":
        if not result.website:
            return "skipped", "No website to crawl", None
        max_pages = max(1, min(50, int(data.get("maxPages") or 10)))
        budget = budget_from_settings(max_pages=max_pages)
        contacts = _run_async(crawl_site(result.website, budget=budget))
        added: list[str] = []
        if contacts.emails:
            result.email = _merge_csv(result.email, contacts.emails, EMAIL_COLUMN_CHARS)
            if not result.email_source:
                result.email_source = "site crawl"
            added.append(f"{len(contacts.emails)} email(s)")
        if contacts.phones:
            result.phone = _merge_csv(result.phone, contacts.phones, PHONE_COLUMN_CHARS)
            added.append(f"{len(contacts.phones)} phone(s)")
        if contacts.mobile_phones:
            result.mobile_phone = _merge_csv(result.mobile_phone, contacts.mobile_phones, 500)
            added.append(f"{len(contacts.mobile_phones)} mobile(s)")
        if contacts.decision_makers and (not result.decision_maker or data.get("overwrite")):
            dm_names = []
            for dm in contacts.decision_makers:
                name = dm.get("name", "").strip()
                title = dm.get("title", "").strip()
                if name:
                    dm_names.append(f"{name}, {title}" if title else name)
            if dm_names:
                result.decision_maker = ", ".join(dm_names)[:500]
                added.append("decision maker")
        for network in SOCIAL_COLUMNS:
            urls = contacts.socials.get(network) or []
            if urls and not getattr(result, network, None):
                setattr(result, network, urls[0][:SOCIAL_COLUMN_CHARS])
                added.append(network)
        other_soc = contacts.socials.get(OTHER_SOCIAL_KEY) or []
        if other_soc:
            result.other_socials = _merge_csv(result.other_socials, other_soc, OTHER_SOCIALS_CHARS)
        summary = f"Crawled {result.website}: {', '.join(added) or 'no new contacts'}"
        return "enriched" if added else "skipped", summary, None

    if node_type == "registry_lookup":
        if result.decision_maker and not data.get("overwrite"):
            return "skipped", "Decision maker already populated", None
        res = lookup_registry(
            mode=str(data.get("registry") or "auto"),
            business_name=result.name or "",
            city=result.city,
            state=result.state,
            country=result.country,
            category=result.category,
            companies_house_api_key=get_enrichment_key(db, "companiesHouseApiKey"),
            opencorporates_api_key=get_enrichment_key(db, "opencorporatesApiKey"),
        )
        if res.found:
            if res.decision_maker:
                result.decision_maker = res.decision_maker[:500]
            if res.phone and not result.phone:
                result.phone = res.phone[:PHONE_COLUMN_CHARS]
            return "enriched", res.summary, None
        return "skipped", res.summary, None

    if node_type == "xray_lookup":
        if result.decision_maker and not data.get("overwrite"):
            return "skipped", "Decision maker already populated", None
        res = search_decision_maker(
            business_name=result.name or "",
            city=result.city,
            provider=str(data.get("provider") or "auto"),
            titles=str(data.get("titles") or "").strip() or None,
            api_keys={
                "serper": get_enrichment_key(db, "serperApiKey"),
                "brave": get_enrichment_key(db, "braveSearchApiKey"),
                "serpapi": get_enrichment_key(db, "serpapiApiKey"),
            },
        )
        if res.found:
            if res.decision_maker:
                result.decision_maker = res.decision_maker[:500]
            if res.linkedin_url and (not result.linkedin or data.get("overwrite")):
                result.linkedin = res.linkedin_url[:SOCIAL_COLUMN_CHARS]
            return "enriched", res.summary, None
        return "skipped", res.summary, None

    if node_type == "pattern_verify":
        if data.get("onlyIfMissingOrGeneric", True) and not _primary_email_is_generic(
            result.email
        ):
            return "skipped", "Lead already has a direct email", None
        domain = _extract_domain(result.website, result.email)
        res = infer_and_verify_email(
            decision_maker=result.decision_maker,
            domain=domain,
            provider=str(data.get("provider") or "auto"),
            api_keys={
                "millionverifier": get_enrichment_key(db, "millionverifierApiKey"),
                "zerobounce": get_enrichment_key(db, "zerobounceApiKey"),
                "neverbounce": get_enrichment_key(db, "neverbounceApiKey"),
            },
            accept_catch_all=bool(data.get("acceptCatchAll")),
            max_candidates=int(data.get("maxCandidates") or 5),
        )
        if res.found and res.email:
            result.email = _merge_csv(result.email, [res.email], EMAIL_COLUMN_CHARS, prepend=True)
            result.email_source = f"pattern:{res.provider}"[:40]
            _append_tags(result, [f"email-{res.status}"])
            return "enriched", res.summary, None
        return "skipped", res.summary, None

    if node_type == "waterfall_enrich":
        if data.get("onlyIfMissingOrGeneric", True) and not _primary_email_is_generic(
            result.email
        ):
            return "skipped", "Skipped paid waterfall: lead already has direct email", None
        domain = _extract_domain(result.website, result.email)
        if not domain:
            return "skipped", "No website/domain for waterfall enrichment", None
        keys = get_all_waterfall_provider_keys(db)
        order = data.get("providers") or get_waterfall_providers(db)
        existing_emails = [e.strip() for e in (result.email or "").split(",") if e.strip()]
        existing_mobiles = [m.strip() for m in (result.mobile_phone or "").split(",") if m.strip()]
        dms = (
            [{"name": result.decision_maker.split(",")[0].strip()}]
            if result.decision_maker
            else []
        )
        wf = _run_async(
            run_waterfall_cascade(
                domain=domain,
                company_name=result.name or "",
                location=" ".join(p for p in (result.city, result.state) if p),
                existing_emails=existing_emails,
                existing_mobiles=existing_mobiles,
                decision_makers=dms,
                provider_keys=keys,
                provider_order=order,
            )
        )
        changes: list[str] = []
        if wf.emails:
            new_only = [e for e in wf.emails if e not in existing_emails]
            if new_only:
                result.email = _merge_csv(result.email, new_only, EMAIL_COLUMN_CHARS, prepend=True)
                result.email_source = f"waterfall:{wf.provider_used or 'api'}"[:40]
                changes.append(f"{len(new_only)} email(s)")
        if wf.mobile_phones:
            new_mob = [m for m in wf.mobile_phones if m not in existing_mobiles]
            if new_mob:
                result.mobile_phone = _merge_csv(result.mobile_phone, new_mob, 500, prepend=True)
                changes.append(f"{len(new_mob)} mobile(s)")
        if changes:
            return "enriched", f"Waterfall ({wf.provider_used}): {', '.join(changes)}", None
        return (
            "skipped",
            f"Waterfall checked ({wf.provider_used or 'none configured'}): no hits",
            None,
        )

    if node_type == "check_generic_email":
        is_gen = _primary_email_is_generic(result.email)
        branch = "generic" if is_gen else "personal"
        summary = (
            "Email is missing or generic/role-based"
            if is_gen
            else f"Direct personal email detected ({extract_primary_email(result.email)})"
        )
        return f"branched_{branch}", summary, branch

    if node_type == "verify_email_mx":
        primary = extract_primary_email(result.email)
        if not primary:
            return "branched_invalid", "No syntactically valid email address", "invalid"
        domain = primary.split("@", 1)[1]
        ok = has_mx_record(domain)
        branch = "valid" if ok else "invalid"
        return (
            f"branched_{branch}",
            f"MX {'valid' if ok else 'missing'} for {domain}",
            branch,
        )

    if node_type == "tech_fingerprint":
        if not result.website:
            return "skipped", "No website to fingerprint", None
        stack = _run_async(fetch_tech_stack(result.website))
        if stack:
            result.tech_stack = ", ".join(stack)[:255]
            return "enriched", f"Detected tech: {result.tech_stack}", None
        return "skipped", "No known tech signatures detected", None

    if node_type == "site_audit":
        audit = audit_website(
            result.website, slow_threshold_ms=int(data.get("slowThresholdMs") or 2500)
        )
        if data.get("addIssueTags", True) and audit.tags:
            _append_tags(result, audit.tags)
        if data.get("appendIssuesToPainPoints") and audit.issues:
            existing = (result.pain_points or "").strip()
            note = "; ".join(audit.issues)
            result.pain_points = f"{existing} | {note}".strip(" |")[:1000]
        return "enriched", audit.summary, None

    if node_type == "clean_data":
        changes = apply_clean_data(
            result,
            strip_legal_suffixes=bool(data.get("stripLegalSuffixes", True)),
            title_case_city=bool(data.get("titleCaseCity", True)),
            normalize_website=bool(data.get("normalizeWebsite", True)),
            normalize_phones=bool(data.get("normalizePhones", True)),
        )
        summary = f"Normalized: {', '.join(changes)}" if changes else "Fields already clean"
        return "enriched", summary, None

    if node_type == "ai_icebreaker":
        if result.ai_icebreaker and not data.get("overwrite"):
            return "skipped", "AI icebreaker already exists", None
        api_key = get_anthropic_api_key(db)
        if not api_key:
            return "skipped", "Anthropic API key not configured", None
        pains = [p.strip() for p in (result.pain_points or "").split("|") if p.strip()]
        gen = IcebreakerGenerator(api_key=api_key)
        text = _run_async(
            gen.generate_icebreaker(
                name=result.name,
                category=result.category,
                pain_points=pains or None,
                positive_highlights=None,
                review_sentiment=result.sentiment_label,
            )
        )
        if text:
            result.ai_icebreaker = text[:1000]
            return "enriched", f"Generated icebreaker ({len(text)} chars)", None
        return "skipped", "AI icebreaker generation returned empty", None

    if node_type == "ai_qualifier":
        criteria = str(data.get("criteria") or "").strip()
        if not criteria:
            return "branched_disqualified", "No qualification criteria configured", "disqualified"
        qres = qualify_lead_with_ai(
            result,
            api_key=get_anthropic_api_key(db),
            criteria_prompt=criteria,
        )
        if qres.get("tags"):
            _append_tags(result, qres["tags"])
        branch = "qualified" if qres.get("qualified") else "disqualified"
        return f"branched_{branch}", f"AI {branch.upper()}: {qres.get('reason')}", branch

    if node_type == "move_to_lead_set":
        target_id_raw = str(data.get("targetLeadSetId") or "").strip()
        if not target_id_raw:
            return "failed", "No target Lead Set configured", None
        try:
            target_id = uuid.UUID(target_id_raw)
        except ValueError:
            return "failed", "Invalid targetLeadSetId", None
        target_set = db.execute(
            select(LeadSet).where(LeadSet.id == target_id, LeadSet.owner_id == automation.owner_id)
        ).scalar_one_or_none()
        if target_set is None:
            return "failed", "Target Lead Set not found", None
        dedupe_key = compute_dedupe_key(result)
        exists = db.execute(
            select(LeadSetMember.id).where(
                LeadSetMember.lead_set_id == target_set.id,
                LeadSetMember.dedupe_key == dedupe_key,
            )
        ).scalar_one_or_none()
        if exists is None:
            db.add(
                LeadSetMember(
                    lead_set_id=target_set.id,
                    result_id=result.id,
                    dedupe_key=dedupe_key,
                )
            )
        if data.get("removeFromSource") and automation.lead_set_id:
            old_member = db.execute(
                select(LeadSetMember).where(
                    LeadSetMember.lead_set_id == automation.lead_set_id,
                    LeadSetMember.result_id == result.id,
                )
            ).scalar_one_or_none()
            if old_member is not None and target_set.id != automation.lead_set_id:
                db.delete(old_member)
        verb = "Moved" if data.get("removeFromSource") else "Copied"
        return "enriched", f"{verb} to Lead Set '{target_set.name}'", None

    if node_type == "push_crm":
        provider = str(data.get("provider") or "hubspot").lower()
        conn = db.execute(
            select(IntegrationConnection).where(IntegrationConnection.provider == provider)
        ).scalar_one_or_none()
        token = (conn.config or {}).get("access_token") if conn else None
        if not token:
            return "skipped", f"CRM '{provider}' is not connected in Integrations", None
        try:
            crm = get_crm_client(provider, token)
            crm.sync_contact(
                {
                    "email": extract_primary_email(result.email),
                    "name": result.decision_maker or result.name,
                    "company": result.name,
                    "phone": result.mobile_phone or result.phone,
                    "website": result.website,
                }
            )
            _append_tags(result, [f"crm-{provider}"])
            return "enriched", f"Synced lead to {provider}", None
        except CRMSyncError as exc:
            return "failed", f"CRM sync failed ({provider}): {exc}", None

    return "skipped", f"Unknown enrichment node '{node_type}'", None
