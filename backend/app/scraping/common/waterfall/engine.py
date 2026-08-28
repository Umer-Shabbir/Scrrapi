"""Waterfall cascade execution engine for email and mobile phone enrichment."""

import logging
from collections.abc import Sequence

import httpx

from app.marketing.enrichment.pattern_verify import normalize_corporate_domain
from app.scraping.common.generic_email import is_generic_email
from app.scraping.common.phone_miner import phone_key
from app.scraping.common.waterfall.base import EnrichmentProvider, WaterfallResult
from app.scraping.common.waterfall.datagma import DatagmaProvider
from app.scraping.common.waterfall.findymail import FindymailProvider
from app.scraping.common.waterfall.hunter import HunterProvider
from app.scraping.common.waterfall.prospeo import ProspeoProvider

logger = logging.getLogger(__name__)

DEFAULT_PROVIDER_ORDER = ("hunter", "prospeo", "datagma", "findymail")

_PROVIDER_FACTORIES = {
    "hunter": HunterProvider,
    "prospeo": ProspeoProvider,
    "datagma": DatagmaProvider,
    "findymail": FindymailProvider,
}


def build_providers(
    provider_keys: dict[str, str] | None = None,
    order: Sequence[str] = DEFAULT_PROVIDER_ORDER,
) -> list[EnrichmentProvider]:
    """Construct configured provider instances in specified waterfall order."""
    keys = provider_keys or {}
    providers: list[EnrichmentProvider] = []
    for name in order:
        clean_name = name.strip().lower()
        factory = _PROVIDER_FACTORIES.get(clean_name)
        if factory is not None:
            api_key = keys.get(clean_name) or keys.get(f"{clean_name}_api_key")
            provider = factory(api_key=api_key)
            providers.append(provider)
    return providers


async def run_waterfall_cascade(
    domain: str,
    company_name: str = "",
    location: str = "",
    existing_emails: list[str] | None = None,
    existing_mobiles: list[str] | None = None,
    decision_makers: list[dict[str, str]] | None = None,
    *,
    providers: list[EnrichmentProvider] | None = None,
    provider_keys: dict[str, str] | None = None,
    provider_order: Sequence[str] = DEFAULT_PROVIDER_ORDER,
    client: httpx.AsyncClient | None = None,
) -> WaterfallResult:
    """Execute waterfall enrichment cascade across providers until direct email and mobile
    are discovered.

    Cascade flow:
    1. If providers not explicitly passed, build from provider_keys & order.
    2. Filter to configured providers (is_configured == True).
    3. Loop through providers sequentially:
       - Query provider with domain, company, location, and existing decision makers.
       - If provider finds direct/personal email, add to accumulated emails.
       - If provider finds mobile phone, add to accumulated mobiles.
       - Track which provider first delivered direct email / mobile.
       - Check if both direct email AND mobile phone have been discovered -> break cascade early.
    4. Return aggregated WaterfallResult.
    """
    accumulated_emails = list(existing_emails or [])
    accumulated_mobiles = list(existing_mobiles or [])
    accumulated_dms = list(decision_makers or [])
    last_provider_used: str | None = None

    if not domain:
        return WaterfallResult(
            emails=accumulated_emails,
            mobile_phones=accumulated_mobiles,
            decision_makers=accumulated_dms,
        )

    corp_domain = normalize_corporate_domain(domain)
    if not corp_domain:
        logger.debug("Skipping waterfall for non-corporate/invalid domain: %s", domain)
        return WaterfallResult(
            emails=accumulated_emails,
            mobile_phones=accumulated_mobiles,
            decision_makers=accumulated_dms,
        )

    active_providers = providers or build_providers(provider_keys, order=provider_order)
    configured_providers = [p for p in active_providers if p.is_configured]

    if not configured_providers:
        logger.debug("No waterfall enrichment providers are configured with API keys.")
        return WaterfallResult(
            emails=accumulated_emails,
            mobile_phones=accumulated_mobiles,
            decision_makers=accumulated_dms,
        )

    owned_client = None if client is not None else httpx.AsyncClient(timeout=10.0)
    active_client = client if client is not None else owned_client
    try:
        for provider in configured_providers:
            # Check if we already have a direct email AND at least one mobile phone
            have_direct_email = any(not is_generic_email(e) for e in accumulated_emails)
            have_mobile = len(accumulated_mobiles) > 0

            if have_direct_email and have_mobile:
                break

            try:
                res = await provider.enrich(
                    domain=corp_domain,
                    company_name=company_name,
                    location=location,
                    decision_makers=accumulated_dms,
                    client=active_client,
                )
            except Exception as exc:
                logger.warning(
                    "Waterfall provider %s encountered an error: %s",
                    provider.name,
                    exc,
                    extra={"provider": provider.name, "domain": corp_domain},
                )
                continue

            # Merge newly discovered emails (case-insensitive dedupe; direct first)
            new_direct_found = False
            existing_emails_lower = {e.lower() for e in accumulated_emails}
            for email in res.emails:
                em_clean = email.strip()
                if em_clean and em_clean.lower() not in existing_emails_lower:
                    existing_emails_lower.add(em_clean.lower())
                    if not is_generic_email(em_clean):
                        accumulated_emails.insert(0, em_clean)
                        new_direct_found = True
                    else:
                        accumulated_emails.append(em_clean)

            # Merge newly discovered mobiles (canonical digits dedupe)
            new_mobile_found = False
            existing_mob_keys = {phone_key(m) for m in accumulated_mobiles if phone_key(m)}
            for mob in res.mobile_phones:
                mob_k = phone_key(mob)
                if mob_k and mob_k not in existing_mob_keys:
                    existing_mob_keys.add(mob_k)
                    accumulated_mobiles.append(mob)
                    new_mobile_found = True

            # Merge newly discovered decision makers
            new_dm_found = False
            existing_dm_names = {
                d.get("name", "").strip().lower() for d in accumulated_dms if d.get("name")
            }
            for dm in res.decision_makers:
                dm_name = dm.get("name", "").strip()
                if dm_name and dm_name.lower() not in existing_dm_names:
                    existing_dm_names.add(dm_name.lower())
                    accumulated_dms.append(dm)
                    new_dm_found = True

            if new_direct_found or new_mobile_found or new_dm_found:
                last_provider_used = provider.name
                logger.info(
                    "Waterfall provider %s enriched domain %s (emails=%s, mobiles=%s, dms=%s)",
                    provider.name,
                    corp_domain,
                    len(res.emails),
                    len(res.mobile_phones),
                    len(res.decision_makers),
                    extra={"provider": provider.name, "domain": corp_domain},
                )
    finally:
        if owned_client is not None:
            await owned_client.aclose()

    return WaterfallResult(
        emails=accumulated_emails,
        mobile_phones=accumulated_mobiles,
        decision_makers=accumulated_dms,
        provider_used=last_provider_used,
    )
