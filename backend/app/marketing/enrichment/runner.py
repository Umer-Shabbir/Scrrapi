"""Unified node execution dispatcher for all Lead Enrichment, AI, and CRM nodes."""

from __future__ import annotations

import asyncio
import atexit
import concurrent.futures
import threading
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
from app.marketing.enrichment.data_clean import apply_clean_data, clean_website
from app.marketing.enrichment.keys import get_enrichment_key
from app.marketing.enrichment.pattern_verify import (
    infer_and_verify_email,
    normalize_corporate_domain,
)
from app.marketing.enrichment.registries import lookup_registry
from app.marketing.enrichment.site_audit import audit_website
from app.marketing.enrichment.xray_search import search_decision_maker
from app.marketing.tokens import extract_primary_email
from app.scraping.common.email_verify import (
    check_email_mx_detailed,
    is_disposable_email_domain,
)
from app.scraping.common.generic_email import (
    extract_valid_emails,
    find_personal_email,
    is_generic_email,
)
from app.scraping.common.site_crawler import budget_from_settings, crawl_site
from app.scraping.common.social_miner import OTHER_KEY as OTHER_SOCIAL_KEY
from app.scraping.common.tech_fingerprint import fetch_tech_stack
from app.scraping.common.waterfall.engine import run_waterfall_cascade
from app.scraping.common.website_finder import (
    is_directory_url,
    search_website_on_startpage,
    search_website_via_api,
    verify_website_detailed,
)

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


_ASYNC_POOL: concurrent.futures.ThreadPoolExecutor | None = None
_ASYNC_POOL_LOCK = threading.Lock()


def _get_async_pool() -> concurrent.futures.ThreadPoolExecutor:
    global _ASYNC_POOL
    if _ASYNC_POOL is None:
        with _ASYNC_POOL_LOCK:
            if _ASYNC_POOL is None:
                _ASYNC_POOL = concurrent.futures.ThreadPoolExecutor(
                    max_workers=4, thread_name_prefix="enrichment-async"
                )
    return _ASYNC_POOL


def _shutdown_async_pool() -> None:
    global _ASYNC_POOL
    with _ASYNC_POOL_LOCK:
        pool = _ASYNC_POOL
        _ASYNC_POOL = None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


atexit.register(_shutdown_async_pool)


def _run_async(coro: Any) -> Any:
    """Safely run an async enrichment coroutine from sync Celery/engine code."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    return _get_async_pool().submit(asyncio.run, coro).result()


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
    """Return True if the lead has no direct personal email in its email field."""
    return find_personal_email(raw_email) is None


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
        overwrite = bool(data.get("overwrite"))
        replace_directory = bool(data.get("replaceDirectoryUrls", True))
        use_api_fallback = bool(data.get("useSearchApiFallback", True))
        existing_raw = (result.website or "").strip() or None
        existing_is_dir = bool(existing_raw and is_directory_url(existing_raw))

        if existing_raw and not overwrite and not (replace_directory and existing_is_dir):
            verified, v_status = _run_async(verify_website_detailed(existing_raw))
            if v_status == "ok" and verified:
                cleaned = clean_website(verified) or verified
                cleaned = cleaned[:500]
                if cleaned != result.website:
                    result.website = cleaned
                    return "enriched", f"Verified & updated website {cleaned}", None
                return "skipped", f"Website already verified ({cleaned})", None
            if v_status in {"blocked", "error"}:
                # Never overwrite a real website because of a WAF/403 block or transient timeout
                return (
                    "skipped",
                    f"Kept existing website ({v_status}: {existing_raw[:80]})",
                    None,
                )
            # `dead` or `invalid` -> try finding a live replacement without wiping if none found

        biz_name = (result.name or "").strip()
        if not biz_name:
            return "skipped", "Missing business name for website search", None
        location = " ".join(p for p in (result.city, result.state) if p)

        found = _run_async(search_website_on_startpage(biz_name, location))
        source = "startpage"
        if not found and use_api_fallback:
            found, api_provider = search_website_via_api(
                biz_name,
                location,
                api_keys={
                    "serper": get_enrichment_key(db, "serperApiKey"),
                    "brave": get_enrichment_key(db, "braveSearchApiKey"),
                    "serpapi": get_enrichment_key(db, "serpapiApiKey"),
                },
            )
            if api_provider:
                source = api_provider

        if found:
            cleaned = clean_website(found) or found
            cleaned = cleaned[:500]
            if cleaned == result.website:
                return "skipped", f"Website already matches best hit ({cleaned})", None
            result.website = cleaned
            return "enriched", f"Found website {cleaned} ({source})", None

        if existing_is_dir and replace_directory:
            return (
                "skipped",
                "Existing URL is a directory/social page; no official site found",
                None,
            )
        return "skipped", "No website found", None

    if node_type == "deep_crawl":
        raw_web = (result.website or "").strip()
        if not raw_web:
            return "skipped", "No website to crawl", None
        target_url = clean_website(raw_web)
        if not target_url:
            return "skipped", f"Invalid website URL ({raw_web[:60]})", None
        if is_directory_url(target_url):
            return "skipped", f"Skipped directory/social URL ({target_url[:80]})", None
        try:
            max_pages = max(1, min(50, int(data.get("maxPages") or 10)))
        except (TypeError, ValueError):
            max_pages = 10
        overwrite = bool(data.get("overwrite"))
        budget = budget_from_settings(max_pages=max_pages)
        contacts = _run_async(crawl_site(target_url, budget=budget))
        if contacts.pages_crawled == 0:
            return "skipped", f"Crawled 0 pages on {target_url} (unreachable or blocked)", None

        added: list[str] = []
        if contacts.emails:
            existing_e = {p.strip().lower() for p in (result.email or "").split(",") if p.strip()}
            new_e = [e for e in contacts.emails if e.lower() not in existing_e]
            if overwrite:
                result.email = _merge_csv(None, contacts.emails, EMAIL_COLUMN_CHARS)
                result.email_source = "site crawl"
                added.append(f"{len(contacts.emails)} email(s)")
            elif new_e:
                result.email = _merge_csv(result.email, new_e, EMAIL_COLUMN_CHARS)
                if not result.email_source:
                    result.email_source = "site crawl"
                added.append(f"{len(new_e)} email(s)")
        if contacts.phones:
            existing_p = {p.strip().lower() for p in (result.phone or "").split(",") if p.strip()}
            new_p = [p for p in contacts.phones if p.lower() not in existing_p]
            if overwrite:
                result.phone = _merge_csv(None, contacts.phones, PHONE_COLUMN_CHARS)
                result.phone_source = "site crawl"
                added.append(f"{len(contacts.phones)} phone(s)")
            elif new_p:
                result.phone = _merge_csv(result.phone, new_p, PHONE_COLUMN_CHARS)
                if not result.phone_source:
                    result.phone_source = "site crawl"
                added.append(f"{len(new_p)} phone(s)")
        if contacts.mobile_phones:
            existing_m = {
                p.strip().lower() for p in (result.mobile_phone or "").split(",") if p.strip()
            }
            new_m = [m for m in contacts.mobile_phones if m.lower() not in existing_m]
            if overwrite:
                result.mobile_phone = _merge_csv(None, contacts.mobile_phones, 500)
                added.append(f"{len(contacts.mobile_phones)} mobile(s)")
            elif new_m:
                result.mobile_phone = _merge_csv(result.mobile_phone, new_m, 500)
                added.append(f"{len(new_m)} mobile(s)")
        if contacts.decision_makers and (not result.decision_maker or overwrite):
            dm_names = []
            for dm in contacts.decision_makers:
                name = dm.get("name", "").strip()
                title = dm.get("title", "").strip()
                if name:
                    dm_names.append(f"{name}, {title}" if title else name)
            if dm_names:
                new_dm_val = ", ".join(dm_names)[:500]
                if new_dm_val != result.decision_maker:
                    result.decision_maker = new_dm_val
                    added.append("decision maker")
        for network in SOCIAL_COLUMNS:
            urls = contacts.socials.get(network) or []
            if urls and (overwrite or not getattr(result, network, None)):
                new_soc = urls[0][:SOCIAL_COLUMN_CHARS]
                if new_soc != getattr(result, network, None):
                    setattr(result, network, new_soc)
                    added.append(network)
        other_soc = contacts.socials.get(OTHER_SOCIAL_KEY) or []
        if other_soc:
            existing_o = {
                p.strip().lower() for p in (result.other_socials or "").split(",") if p.strip()
            }
            new_o = [u for u in other_soc if u.lower() not in existing_o]
            if overwrite:
                result.other_socials = _merge_csv(None, other_soc, OTHER_SOCIALS_CHARS)
                added.append(f"{len(other_soc)} other social(s)")
            elif new_o:
                result.other_socials = _merge_csv(
                    result.other_socials, new_o, OTHER_SOCIALS_CHARS
                )
                added.append(f"{len(new_o)} other social(s)")
        summary = (
            f"Crawled {contacts.pages_crawled} page(s) on {target_url}: "
            f"{', '.join(added) or 'no new contacts'}"
        )
        return "enriched" if added else "skipped", summary, None

    if node_type == "registry_lookup":
        overwrite = bool(data.get("overwrite"))
        if result.decision_maker and not overwrite:
            return "skipped", "Decision maker already populated", None
        biz_name = (result.name or "").strip()
        if not biz_name:
            return "skipped", "Missing business name for registry lookup", None
        res = lookup_registry(
            mode=str(data.get("registry") or "auto"),
            business_name=biz_name,
            city=result.city,
            state=result.state,
            country=result.country,
            category=result.category,
            companies_house_api_key=get_enrichment_key(db, "companiesHouseApiKey"),
            opencorporates_api_key=get_enrichment_key(db, "opencorporatesApiKey"),
            nzbn_api_key=get_enrichment_key(db, "nzbnApiKey"),
            abr_guid=get_enrichment_key(db, "abrGuid"),
        )
        if res.found:
            changed: list[str] = []
            if res.decision_maker and res.decision_maker[:500] != result.decision_maker:
                result.decision_maker = res.decision_maker[:500]
                changed.append("decision maker")
            if res.phone and (overwrite or not result.phone):
                new_phone = res.phone[:PHONE_COLUMN_CHARS]
                if new_phone != result.phone:
                    result.phone = new_phone
                    if not result.phone_source:
                        result.phone_source = f"registry:{res.registry}"[:40]
                    changed.append("phone")
            if res.email and (overwrite or not result.email):
                new_email = res.email.strip().lower()[:EMAIL_COLUMN_CHARS]
                if new_email and new_email != result.email:
                    result.email = new_email
                    if not result.email_source:
                        result.email_source = f"registry:{res.registry}"[:40]
                    changed.append("email")
            if changed:
                return "enriched", res.summary, None
            return "skipped", f"{res.summary} (no new fields)", None
        return "skipped", res.summary, None

    if node_type == "xray_lookup":
        overwrite = bool(data.get("overwrite"))
        if result.decision_maker and not overwrite:
            return "skipped", "Decision maker already populated", None
        biz_name = (result.name or "").strip()
        if not biz_name:
            return "skipped", "Missing business name for X-Ray search", None
        res = search_decision_maker(
            business_name=biz_name,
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
            changed: list[str] = []
            if res.decision_maker and res.decision_maker[:500] != result.decision_maker:
                result.decision_maker = res.decision_maker[:500]
                changed.append("decision maker")
            if res.linkedin_url and (not result.linkedin or overwrite):
                new_li = res.linkedin_url[:SOCIAL_COLUMN_CHARS]
                if new_li != result.linkedin:
                    result.linkedin = new_li
                    changed.append("linkedin")
            if changed:
                return "enriched", res.summary, None
            return "skipped", f"{res.summary} (no new fields)", None
        return "skipped", res.summary, None

    if node_type == "pattern_verify":
        if data.get("onlyIfMissingOrGeneric", True) and not _primary_email_is_generic(
            result.email
        ):
            return "skipped", "Lead already has a direct email", None
        domain = _extract_domain(result.website, result.email)
        try:
            max_candidates = max(1, min(7, int(data.get("maxCandidates") or 5)))
        except (TypeError, ValueError):
            max_candidates = 5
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
            max_candidates=max_candidates,
        )
        if res.found and res.email:
            curr_emails = [p.strip().lower() for p in (result.email or "").split(",") if p.strip()]
            if res.email.lower() in curr_emails:
                return "skipped", f"{res.summary} (already on lead)", None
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
        raw_domain = _extract_domain(result.website, result.email)
        domain = normalize_corporate_domain(raw_domain)
        if not domain:
            return (
                "skipped",
                "Skipped paid waterfall: needs a valid corporate domain (skips webmail/directory)",
                None,
            )
        keys = get_all_waterfall_provider_keys(db)
        if not keys:
            return (
                "skipped",
                "No waterfall API keys configured (Hunter / Prospeo / Datagma / Findymail)",
                None,
            )
        raw_order = data.get("providers") or get_waterfall_providers(db)
        order = [str(p).strip().lower() for p in raw_order if str(p).strip()]
        if not order:
            return "skipped", "No waterfall providers selected on this node", None
        existing_emails = [e.strip() for e in (result.email or "").split(",") if e.strip()]
        existing_emails_low = {e.lower() for e in existing_emails}
        existing_mobiles = [m.strip() for m in (result.mobile_phone or "").split(",") if m.strip()]
        from app.scraping.common.phone_miner import phone_key

        existing_mob_keys = {phone_key(m) for m in existing_mobiles if phone_key(m)}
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
            new_only = [e for e in wf.emails if e.strip().lower() not in existing_emails_low]
            if new_only:
                result.email = _merge_csv(result.email, new_only, EMAIL_COLUMN_CHARS, prepend=True)
                result.email_source = f"waterfall:{wf.provider_used or 'api'}"[:40]
                changes.append(f"{len(new_only)} email(s)")
        if wf.mobile_phones:
            new_mob = [
                m
                for m in wf.mobile_phones
                if phone_key(m) and phone_key(m) not in existing_mob_keys
            ]
            if new_mob:
                result.mobile_phone = _merge_csv(result.mobile_phone, new_mob, 500, prepend=True)
                changes.append(f"{len(new_mob)} mobile(s)")
        if wf.decision_makers and not result.decision_maker:
            dm_top = wf.decision_makers[0]
            dm_name = dm_top.get("name", "").strip()
            dm_title = dm_top.get("title", "").strip()
            if dm_name:
                result.decision_maker = (
                    f"{dm_name}, {dm_title}" if dm_title else dm_name
                )[:500]
                changes.append("decision maker")
        if changes:
            return "enriched", f"Waterfall ({wf.provider_used}): {', '.join(changes)}", None
        return (
            "skipped",
            f"Waterfall checked ({', '.join(order)}): no new contacts found",
            None,
        )

    if node_type == "check_generic_email":
        check_mode = str(data.get("checkMode") or "any_personal").lower()
        promote = bool(data.get("promotePersonalEmail", True))
        if check_mode == "primary_only":
            primary = extract_primary_email(result.email)
            is_gen = not primary or is_generic_email(primary)
            target_personal = None if is_gen else primary
            branch = "generic" if is_gen else "personal"
            summary = (
                "Primary email is missing or generic/role-based"
                if is_gen
                else f"Direct personal primary email detected ({primary})"
            )
        else:
            target_personal = find_personal_email(result.email)
            is_gen = target_personal is None
            branch = "generic" if is_gen else "personal"
            if is_gen:
                summary = "All emails are missing or generic/role-based"
            else:
                primary = extract_primary_email(result.email)
                promoted_note = ""
                if (
                    promote
                    and primary
                    and primary.lower() != target_personal.lower()
                ):
                    curr_emails = [
                        p.strip() for p in (result.email or "").split(",") if p.strip()
                    ]
                    reordered = [target_personal] + [
                        p for p in curr_emails if p.lower() != target_personal.lower()
                    ]
                    result.email = ", ".join(reordered)[:EMAIL_COLUMN_CHARS]
                    promoted_note = " (promoted to primary)"
                summary = f"Direct personal email detected ({target_personal}){promoted_note}"
        return f"branched_{branch}", summary, branch

    if node_type == "verify_email_mx":
        mx_mode = str(data.get("mxCheckMode") or "any_valid").lower()
        promote_valid = bool(data.get("promoteValidEmail", True))
        reject_disposable = bool(data.get("rejectDisposable", True))
        fail_open_timeout = bool(data.get("failOpenOnTimeout", True))

        candidates = (
            [extract_primary_email(result.email)]
            if mx_mode == "primary_only"
            else extract_valid_emails(result.email)
        )
        candidates = [c for c in candidates if c]
        if not candidates:
            return "branched_invalid", "No syntactically valid email address", "invalid"

        primary_orig = candidates[0]
        reasons: list[str] = []
        saw_timeout = False
        timeout_domain = ""

        for cand in candidates:
            domain = cand.split("@", 1)[1].lower()
            if reject_disposable and is_disposable_email_domain(domain):
                reasons.append(f"{domain} (disposable)")
                continue
            ok, mx_status = check_email_mx_detailed(domain)
            if ok:
                promoted_note = ""
                if (
                    mx_mode != "primary_only"
                    and promote_valid
                    and cand.lower() != primary_orig.lower()
                ):
                    curr_emails = [
                        p.strip() for p in (result.email or "").split(",") if p.strip()
                    ]
                    reordered = [cand] + [
                        p for p in curr_emails if p.lower() != cand.lower()
                    ]
                    result.email = ", ".join(reordered)[:EMAIL_COLUMN_CHARS]
                    promoted_note = " (promoted to primary)"
                return "branched_valid", f"MX valid for {domain}{promoted_note}", "valid"
            if mx_status == "timeout":
                saw_timeout = True
                timeout_domain = domain
                reasons.append(f"{domain} (DNS timeout)")
            elif mx_status == "null_mx":
                reasons.append(f"{domain} (null MX — rejects mail)")
            else:
                reasons.append(f"{domain} ({mx_status})")

        if saw_timeout and fail_open_timeout:
            return (
                "branched_valid",
                f"DNS timeout for {timeout_domain} (allowed via fail-open)",
                "valid",
            )
        return "branched_invalid", f"Invalid MX: {', '.join(reasons[:3])}", "invalid"

    if node_type == "tech_fingerprint":
        overwrite = bool(data.get("overwrite"))
        if result.tech_stack and not overwrite:
            return "skipped", "Tech stack already populated", None
        raw_web = (result.website or "").strip()
        if not raw_web:
            return "skipped", "No website to fingerprint", None
        target_url = clean_website(raw_web)
        if not target_url:
            return "skipped", f"Invalid website URL ({raw_web[:60]})", None
        if is_directory_url(target_url):
            return "skipped", f"Skipped directory/social URL ({target_url[:80]})", None
        stack = _run_async(fetch_tech_stack(target_url))
        if stack:
            new_stack = ", ".join(stack)[:255]
            if new_stack == result.tech_stack:
                return "skipped", f"Tech stack unchanged: {new_stack}", None
            result.tech_stack = new_stack
            return "enriched", f"Detected tech: {result.tech_stack}", None
        return "skipped", "No known tech signatures detected", None

    if node_type == "site_audit":
        try:
            slow_ms = max(500, min(15_000, int(data.get("slowThresholdMs") or 2500)))
        except (TypeError, ValueError):
            slow_ms = 2500
        audit = audit_website(result.website, slow_threshold_ms=slow_ms)
        if not audit.ok and not audit.tags and not audit.issues:
            return "skipped", audit.summary, None
        if data.get("addIssueTags", True) and audit.tags:
            _append_tags(result, audit.tags)
        if data.get("appendIssuesToPainPoints") and audit.issues:
            existing = (result.pain_points or "").strip()
            existing_parts = {p.strip().lower() for p in existing.split("|") if p.strip()}
            note = "; ".join(audit.issues)
            if note.lower() not in existing_parts:
                result.pain_points = f"{existing} | {note}".strip(" |")[:1000]
        return "enriched", audit.summary, None

    if node_type == "clean_data":
        strip_legal = bool(data.get("stripLegalSuffixes", True))
        title_city = bool(data.get("titleCaseCity", True))
        norm_web = bool(data.get("normalizeWebsite", True))
        norm_phones = bool(data.get("normalizePhones", True))
        norm_emails = bool(data.get("normalizeEmails", True))
        if not any((strip_legal, title_city, norm_web, norm_phones, norm_emails)):
            return "skipped", "No cleaning rules enabled", None
        changes = apply_clean_data(
            result,
            strip_legal_suffixes=strip_legal,
            title_case_city=title_city,
            normalize_website=norm_web,
            normalize_phones=norm_phones,
            normalize_emails=norm_emails,
        )
        if changes:
            return "enriched", f"Normalized: {', '.join(changes)}", None
        return "skipped", "Fields already clean", None

    if node_type == "ai_icebreaker":
        if result.ai_icebreaker and not data.get("overwrite"):
            return "skipped", "AI icebreaker already exists", None
        api_key = get_anthropic_api_key(db)
        if not api_key:
            return "skipped", "Anthropic API key not configured", None
        pains = [p.strip() for p in (result.pain_points or "").split("|") if p.strip()]
        tags = [t.strip() for t in (result.tags or "").split(",") if t.strip()]
        model = str(data.get("model") or "").strip() or None
        tone = str(data.get("tone") or "conversational").strip()
        custom = str(data.get("customInstructions") or "").strip() or None
        gen = (
            IcebreakerGenerator(api_key=api_key, model=model)
            if model
            else IcebreakerGenerator(api_key=api_key)
        )
        text = _run_async(
            gen.generate_icebreaker(
                name=result.name,
                category=result.category,
                pain_points=pains or None,
                positive_highlights=None,
                review_sentiment=result.sentiment_label,
                city=result.city,
                state=result.state,
                rating=result.rating,
                reviews_count=result.reviews_count,
                tech_stack=result.tech_stack,
                is_unclaimed=result.is_unclaimed,
                tags=tags or None,
                tone=tone,
                custom_instructions=custom,
            )
        )
        if text:
            result.ai_icebreaker = text[:1000]
            return "enriched", f"Generated icebreaker ({len(text)} chars)", None
        reason = gen.last_error or "returned empty"
        return "skipped", f"AI icebreaker skipped: {reason}", None

    if node_type == "ai_qualifier":
        criteria = str(data.get("criteria") or "").strip()
        if not criteria:
            return "branched_disqualified", "No qualification criteria configured", "disqualified"
        model = str(data.get("model") or "").strip() or None
        qres = (
            qualify_lead_with_ai(
                result,
                api_key=get_anthropic_api_key(db),
                criteria_prompt=criteria,
                model=model,
            )
            if model
            else qualify_lead_with_ai(
                result,
                api_key=get_anthropic_api_key(db),
                criteria_prompt=criteria,
            )
        )
        if not qres.get("ok"):
            branch = "qualified" if data.get("failOpenOnError") else "disqualified"
            return (
                f"branched_{branch}",
                f"AI ERROR ({branch.upper()}): {qres.get('reason')}",
                branch,
            )
        if data.get("applyAiTags", True) and qres.get("tags"):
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
        if automation.lead_set_id and target_id == automation.lead_set_id:
            return "skipped", "Target Lead Set is the same as source Lead Set", None
        target_set = db.execute(
            select(LeadSet).where(LeadSet.id == target_id, LeadSet.owner_id == automation.owner_id)
        ).scalar_one_or_none()
        if target_set is None:
            return "failed", "Target Lead Set not found", None

        dedupe_key = compute_dedupe_key(result)
        exists = (
            db.execute(
                select(LeadSetMember.id).where(
                    LeadSetMember.lead_set_id == target_set.id,
                    (LeadSetMember.dedupe_key == dedupe_key)
                    | (LeadSetMember.result_id == result.id),
                )
            )
            .scalars()
            .first()
        )
        added_to_target = False
        if exists is None:
            db.add(
                LeadSetMember(
                    lead_set_id=target_set.id,
                    result_id=result.id,
                    dedupe_key=dedupe_key,
                )
            )
            db.flush()
            added_to_target = True

        removed_from_source = False
        if data.get("removeFromSource") and automation.lead_set_id:
            old_members = (
                db.execute(
                    select(LeadSetMember).where(
                        LeadSetMember.lead_set_id == automation.lead_set_id,
                        LeadSetMember.result_id == result.id,
                    )
                )
                .scalars()
                .all()
            )
            for old_member in old_members:
                db.delete(old_member)
                removed_from_source = True
            if removed_from_source:
                db.flush()

        if added_to_target:
            verb = "Moved" if removed_from_source else "Copied"
            return "enriched", f"{verb} to Lead Set '{target_set.name}'", None
        if removed_from_source:
            return (
                "enriched",
                f"Removed from source (already in Lead Set '{target_set.name}')",
                None,
            )
        return "skipped", f"Already in Lead Set '{target_set.name}'", None

    if node_type == "push_crm":
        provider = str(data.get("provider") or "hubspot").strip().lower()
        if provider == "ghl":
            provider = "gohighlevel"
        sync_tag = f"crm-{provider}"
        if data.get("skipIfAlreadySynced", True):
            curr_tags = {t.strip().lower() for t in (result.tags or "").split(",") if t.strip()}
            if sync_tag in curr_tags:
                return "skipped", f"Lead already synced to {provider}", None
        conn = db.execute(
            select(IntegrationConnection).where(IntegrationConnection.provider == provider)
        ).scalar_one_or_none()
        cfg = (conn.config or {}) if conn else {}
        token = cfg.get("access_token")
        if not token:
            return "skipped", f"CRM '{provider}' is not connected in Integrations", None
        primary_email = extract_primary_email(result.email)
        primary_phone = (result.mobile_phone or result.phone or "").split(",")[0].strip() or None
        if not primary_email and not primary_phone and not (result.name or "").strip():
            return "skipped", "Lead has no email, phone, or name to sync", None
        try:
            crm = get_crm_client(
                provider,
                token,
                location_id=str(cfg.get("location_id") or cfg.get("locationId") or "").strip()
                or None,
            )
            sync_res = crm.sync_contact(
                {
                    "email": primary_email,
                    "name": result.decision_maker or result.name,
                    "company": result.name,
                    "phone": primary_phone,
                    "website": result.website,
                }
            )
            _append_tags(result, [sync_tag])
            from app.marketing.time_utils import utc_now

            status_lbl = sync_res.get("status") or "synced"
            if conn is not None:
                conn.last_event_at = utc_now()
                conn.last_event_summary = (
                    f"{status_lbl.title()} {result.name or primary_email or 'lead'}"
                )[:255]
            return "enriched", f"Synced lead to {provider} ({status_lbl})", None
        except (CRMSyncError, ValueError) as exc:
            return "failed", f"CRM sync failed ({provider}): {exc}", None

    return "skipped", f"Unknown enrichment node '{node_type}'", None
