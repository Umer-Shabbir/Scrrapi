"""Marketing module API router: Email Accounts, Gmail OAuth2, Email Templates,
and Automations (canvas graph, validation, lifecycle, test-send, enrollments,
and message/step timelines).

Mounted at `/api/marketing`.
"""

from __future__ import annotations

import html as html_lib
import logging
import uuid
from datetime import datetime, timedelta  # noqa: F401
from typing import Any
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_app_db, get_current_user, require_owner
from app.core.config import get_settings
from app.core.scheduling import InvalidCadence, next_run_after, validate_cadence
from app.db.models.job import Job
from app.db.models.lead_set import LeadSet, LeadSetMember
from app.db.models.marketing import (
    DEFAULT_SEND_WINDOW,
    ENROLLMENT_RUNNING_STATUSES,
    Automation,
    AutomationEnrollment,
    AutomationMessage,
    AutomationNodeQueue,
    AutomationStepLog,
    EmailAccount,
    EmailTemplate,
    SocialAccount,
)
from app.db.models.result import Result
from app.db.models.user import User
from app.marketing.alerts import get_alert_settings, save_alert_settings, send_marketing_alert
from app.marketing.batching import (
    clear_automation_queue_rows,
    clone_runtime,
    compute_edge_queue_telemetry,
    compute_node_queue_telemetry,
    delete_queue_row,
    get_node_runtime,
    get_queue_meta,
    inspect_node_queues,
    reset_runtime_on_stop,
    upsert_queue_row,
)
from app.marketing.circuit_breaker import effective_daily_limit
from app.marketing.crypto import decrypt_json, encrypt_json
from app.marketing.engine import sync_enrollments
from app.marketing.enrichment.keys import (
    ENRICHMENT_KEY_SPECS,
    get_enrichment_key_status,
    set_enrichment_key,
)
from app.marketing.gmail_oauth import (
    GmailOAuthError,
    build_auth_url,
    create_oauth_state,
    decode_oauth_state,
    exchange_code_for_tokens,
    google_oauth_configured,
)
from app.marketing.graph import default_graph, index_graph, validate_graph
from app.marketing.html_sanitize import sanitize_signature_html
from app.marketing.mailers import (
    MailerError,
    OutboundEmail,
    send_for_account,
    test_gmail_api_connection,
    test_imap_connection,
    test_smtp_connection,
)
from app.marketing.simulator import simulate_workflow
from app.marketing.time_utils import utc_now
from app.marketing.tokens import (
    TOKEN_CATALOG,
    build_lead_context,
    extract_primary_email,
    render_template,
)
from app.marketing.unsubscribe import (
    UnsubscribeTokenError,
    apply_unsubscribe,
    decode_unsubscribe_token,
)

router = APIRouter()
logger = logging.getLogger(__name__)


# --------------------------------------------------------------------- schemas


class SmtpAccountCreateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    label: str = Field(min_length=1, max_length=255)
    provider: str = Field(default="smtp_imap")  # gmail_smtp | smtp_imap
    email_address: str = Field(min_length=3, max_length=255, alias="emailAddress")
    sender_name: str | None = Field(default=None, max_length=255, alias="senderName")
    signature_text: str | None = Field(default=None, alias="signatureText")
    signature_html: str | None = Field(default=None, alias="signatureHtml")
    daily_send_limit: int = Field(default=50, ge=1, le=5000, alias="dailySendLimit")
    min_send_interval_s: int = Field(default=60, ge=0, le=3600, alias="minSendIntervalS")
    warmup_enabled: bool = Field(default=False, alias="warmupEnabled")
    warmup_start_limit: int = Field(default=10, ge=1, le=500, alias="warmupStartLimit")
    warmup_daily_increment: int = Field(default=5, ge=0, le=100, alias="warmupDailyIncrement")
    bounce_pause_threshold_pct: int = Field(
        default=5, ge=0, le=100, alias="bouncePauseThresholdPct"
    )

    smtp_host: str = Field(default="", alias="smtpHost")
    smtp_port: int = Field(default=465, ge=1, le=65535, alias="smtpPort")
    smtp_security: str = Field(default="ssl", alias="smtpSecurity")  # ssl | starttls | none
    smtp_username: str = Field(default="", alias="smtpUsername")
    smtp_password: str = Field(min_length=1, alias="smtpPassword")

    imap_host: str | None = Field(default=None, alias="imapHost")
    imap_port: int = Field(default=993, ge=1, le=65535, alias="imapPort")
    imap_security: str = Field(default="ssl", alias="imapSecurity")
    imap_username: str | None = Field(default=None, alias="imapUsername")
    imap_password: str | None = Field(default=None, alias="imapPassword")
    verify_on_save: bool = Field(default=True, alias="verifyOnSave")


class EmailAccountUpdateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    label: str | None = Field(default=None, min_length=1, max_length=255)
    sender_name: str | None = Field(default=None, max_length=255, alias="senderName")
    signature_text: str | None = Field(default=None, alias="signatureText")
    signature_html: str | None = Field(default=None, alias="signatureHtml")
    status: str | None = None
    daily_send_limit: int | None = Field(default=None, ge=1, le=5000, alias="dailySendLimit")
    min_send_interval_s: int | None = Field(default=None, ge=0, le=3600, alias="minSendIntervalS")
    warmup_enabled: bool | None = Field(default=None, alias="warmupEnabled")
    warmup_start_limit: int | None = Field(default=None, ge=1, le=500, alias="warmupStartLimit")
    warmup_daily_increment: int | None = Field(
        default=None, ge=0, le=100, alias="warmupDailyIncrement"
    )
    bounce_pause_threshold_pct: int | None = Field(
        default=None, ge=0, le=100, alias="bouncePauseThresholdPct"
    )

    smtp_host: str | None = Field(default=None, alias="smtpHost")
    smtp_port: int | None = Field(default=None, ge=1, le=65535, alias="smtpPort")
    smtp_security: str | None = Field(default=None, alias="smtpSecurity")
    smtp_username: str | None = Field(default=None, alias="smtpUsername")
    smtp_password: str | None = Field(default=None, alias="smtpPassword")
    imap_host: str | None = Field(default=None, alias="imapHost")
    imap_port: int | None = Field(default=None, ge=1, le=65535, alias="imapPort")
    imap_security: str | None = Field(default=None, alias="imapSecurity")
    imap_username: str | None = Field(default=None, alias="imapUsername")
    imap_password: str | None = Field(default=None, alias="imapPassword")


class TestSendRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    to: str = Field(min_length=3, max_length=255)
    subject: str = Field(default="Test email from Mapscrape Automation", max_length=500)
    body_text: str = Field(
        default="If you received this message, your email sender account is configured correctly.",
        alias="bodyText",
    )
    body_html: str | None = Field(default=None, alias="bodyHtml")


class EmailTemplateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    subject: str = Field(default="", max_length=500)
    body_text: str = Field(default="", alias="bodyText")
    body_html: str | None = Field(default=None, alias="bodyHtml")


class EmailTemplateUpdateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    subject: str | None = Field(default=None, max_length=500)
    body_text: str | None = Field(default=None, alias="bodyText")
    body_html: str | None = Field(default=None, alias="bodyHtml")


class PreviewTemplateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    subject: str = ""
    body_text: str = Field(default="", alias="bodyText")
    body_html: str | None = Field(default=None, alias="bodyHtml")
    result_id: str | None = Field(default=None, alias="resultId")
    lead_set_id: str | None = Field(default=None, alias="leadSetId")
    account_id: str | None = Field(default=None, alias="accountId")


class CreateAutomationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    lead_set_id: str | None = Field(default=None, alias="leadSetId")
    auto_enroll_new_leads: bool = Field(default=True, alias="autoEnrollNewLeads")
    schedule_cron: str | None = Field(default=None, max_length=100, alias="scheduleCron")
    timezone: str = Field(default="UTC", max_length=64)
    send_window: dict[str, Any] | None = Field(default=None, alias="sendWindow")
    stop_on_reply: bool = Field(default=True, alias="stopOnReply")
    stop_on_bounce: bool = Field(default=True, alias="stopOnBounce")
    respect_suppression: bool = Field(default=True, alias="respectSuppression")
    verify_mx_before_send: bool = Field(default=False, alias="verifyMxBeforeSend")
    include_unsubscribe_footer: bool = Field(default=False, alias="includeUnsubscribeFooter")
    bounce_pause_threshold_pct: int = Field(
        default=8, ge=0, le=100, alias="bouncePauseThresholdPct"
    )
    graph: dict[str, Any] | None = None


class UpdateAutomationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    lead_set_id: str | None = Field(default=None, alias="leadSetId")
    auto_enroll_new_leads: bool | None = Field(default=None, alias="autoEnrollNewLeads")
    schedule_cron: str | None = Field(default=None, max_length=100, alias="scheduleCron")
    timezone: str | None = Field(default=None, max_length=64)
    send_window: dict[str, Any] | None = Field(default=None, alias="sendWindow")
    stop_on_reply: bool | None = Field(default=None, alias="stopOnReply")
    stop_on_bounce: bool | None = Field(default=None, alias="stopOnBounce")
    respect_suppression: bool | None = Field(default=None, alias="respectSuppression")
    verify_mx_before_send: bool | None = Field(default=None, alias="verifyMxBeforeSend")
    include_unsubscribe_footer: bool | None = Field(default=None, alias="includeUnsubscribeFooter")
    bounce_pause_threshold_pct: int | None = Field(
        default=None, ge=0, le=100, alias="bouncePauseThresholdPct"
    )
    graph: dict[str, Any] | None = None


class AlertSettingsRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    webhook_url: str | None = Field(default=None, alias="webhookUrl", max_length=2048)
    alert_on_reply: bool | None = Field(default=None, alias="alertOnReply")
    alert_on_account_error: bool | None = Field(default=None, alias="alertOnAccountError")
    alert_on_bounce_pause: bool | None = Field(default=None, alias="alertOnBouncePause")


class SimulateAutomationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    result_id: str | None = Field(default=None, alias="resultId")
    simulate_replied: bool = Field(default=False, alias="simulateReplied")
    simulate_bounced: bool = Field(default=False, alias="simulateBounced")
    simulate_ab_variant: str = Field(default="a", alias="simulateAbVariant")


class InboxReplyRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    account_id: str | None = Field(default=None, alias="accountId")
    body_text: str = Field(min_length=1, alias="bodyText")
    subject: str | None = Field(default=None, max_length=500)


class EnrichmentKeysUpdateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    serperApiKey: str | None = None
    braveSearchApiKey: str | None = None
    serpapiApiKey: str | None = None
    millionverifierApiKey: str | None = None
    zerobounceApiKey: str | None = None
    neverbounceApiKey: str | None = None
    companiesHouseApiKey: str | None = None
    opencorporatesApiKey: str | None = None
    nzbnApiKey: str | None = None
    abrGuid: str | None = None


class TestNodeEmailRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    account_id: str = Field(alias="accountId")
    to: str = Field(min_length=3, max_length=255)
    subject: str = Field(default="", max_length=500)
    body_text: str = Field(default="", alias="bodyText")
    body_html: str | None = Field(default=None, alias="bodyHtml")
    result_id: str | None = Field(default=None, alias="resultId")


# --------------------------------------------------------------------- helpers


def _parse_uuid(raw: str, label: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid {label}",
        ) from exc


def _get_owned_account(db: Session, account_id: str, user: User) -> EmailAccount:
    aid = _parse_uuid(account_id, "account id")
    account = db.execute(
        select(EmailAccount).where(EmailAccount.id == aid, EmailAccount.owner_id == user.id)
    ).scalar_one_or_none()
    if account is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email account not found")
    return account


def _get_owned_template(db: Session, template_id: str, user: User) -> EmailTemplate:
    tid = _parse_uuid(template_id, "template id")
    tmpl = db.execute(
        select(EmailTemplate).where(EmailTemplate.id == tid, EmailTemplate.owner_id == user.id)
    ).scalar_one_or_none()
    if tmpl is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Email template not found"
        )
    return tmpl


def _get_owned_automation(db: Session, automation_id: str, user: User) -> Automation:
    aid = _parse_uuid(automation_id, "automation id")
    auto = db.execute(
        select(Automation).where(Automation.id == aid, Automation.owner_id == user.id)
    ).scalar_one_or_none()
    if auto is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
    return auto


def _get_owned_lead_set(db: Session, lead_set_id: str, user: User) -> LeadSet:
    sid = _parse_uuid(lead_set_id, "leadSetId")
    ls = db.execute(
        select(LeadSet).where(LeadSet.id == sid, LeadSet.owner_id == user.id)
    ).scalar_one_or_none()
    if ls is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead Set not found")
    return ls


def _owned_accounts_map(db: Session, user: User) -> dict[str, str]:
    rows = db.execute(
        select(EmailAccount.id, EmailAccount.provider).where(EmailAccount.owner_id == user.id)
    ).all()
    return {str(aid): provider for aid, provider in rows}


def _owned_social_accounts_map(db: Session, user: User) -> dict[str, str]:
    rows = db.execute(
        select(SocialAccount.id, SocialAccount.platform).where(SocialAccount.owner_id == user.id)
    ).all()
    return {str(aid): platform for aid, platform in rows}


def _account_dict(account: EmailAccount) -> dict[str, Any]:
    creds: dict[str, Any] = {}
    try:
        creds = decrypt_json(account.credentials_encrypted)
    except Exception:  # noqa: BLE001
        pass

    now = utc_now()
    today = now.date()
    sent_today = account.sent_today_count if account.sent_today_date == today else 0
    return {
        "id": str(account.id),
        "label": account.label,
        "provider": account.provider,
        "emailAddress": account.email_address,
        "senderName": account.sender_name,
        "signatureText": account.signature_text,
        "signatureHtml": account.signature_html,
        "status": account.status,
        "dailySendLimit": account.daily_send_limit,
        "effectiveDailyLimit": effective_daily_limit(account, now),
        "minSendIntervalS": account.min_send_interval_s,
        "warmupEnabled": account.warmup_enabled,
        "warmupStartLimit": account.warmup_start_limit,
        "warmupDailyIncrement": account.warmup_daily_increment,
        "warmupStartedAt": (
            account.warmup_started_at.isoformat() if account.warmup_started_at else None
        ),
        "bouncePauseThresholdPct": account.bounce_pause_threshold_pct,
        "pausedReason": account.paused_reason,
        "sentTodayCount": sent_today,
        "lastSentAt": account.last_sent_at.isoformat() if account.last_sent_at else None,
        "lastVerifiedAt": (
            account.last_verified_at.isoformat() if account.last_verified_at else None
        ),
        "lastReplySyncAt": (
            account.last_reply_sync_at.isoformat() if account.last_reply_sync_at else None
        ),
        "lastError": account.last_error,
        "smtpHost": creds.get("smtp_host"),
        "smtpPort": creds.get("smtp_port"),
        "smtpSecurity": creds.get("smtp_security"),
        "smtpUsername": creds.get("smtp_username"),
        "imapHost": creds.get("imap_host"),
        "imapPort": creds.get("imap_port"),
        "imapSecurity": creds.get("imap_security"),
        "imapUsername": creds.get("imap_username"),
        "hasPassword": bool(creds.get("smtp_password")),
        "createdAt": account.created_at.isoformat(),
        "updatedAt": account.updated_at.isoformat(),
    }


def _template_dict(tmpl: EmailTemplate) -> dict[str, Any]:
    return {
        "id": str(tmpl.id),
        "name": tmpl.name,
        "description": tmpl.description,
        "subject": tmpl.subject,
        "bodyText": tmpl.body_text,
        "bodyHtml": tmpl.body_html,
        "createdAt": tmpl.created_at.isoformat(),
        "updatedAt": tmpl.updated_at.isoformat(),
    }


_NODE_CATEGORY_MAP: dict[str, str] = {
    # Enrichment & Hygiene
    "clean_data": "enrichment",
    "find_website": "enrichment",
    "deep_crawl": "enrichment",
    "check_generic_email": "enrichment",
    "registry_lookup": "enrichment",
    "xray_lookup": "enrichment",
    "pattern_verify": "enrichment",
    "waterfall_enrich": "enrichment",
    "verify_email_mx": "enrichment",
    "tech_fingerprint": "enrichment",
    "site_audit": "enrichment",
    "facebook_scraper": "enrichment",
    "instagram_scraper": "enrichment",
    "linkedin_scraper": "enrichment",
    # AI
    "ai_icebreaker": "ai",
    "ai_qualifier": "ai",
    # Email Outreach
    "send_gmail": "email",
    "send_smtp": "email",
    # Logic & Timing
    "delay": "logic",
    "condition": "logic",
    "ab_split": "logic",
    # CRM & Webhooks
    "push_crm": "crm",
    "webhook": "crm",
    # Lead Routing & Updates
    "move_to_lead_set": "routing",
    "update_lead": "routing",
    # Lifecycle
    "start": "lifecycle",
    "stop": "lifecycle",
}

_CATEGORY_DISPLAY_LABEL: dict[str, str] = {
    "enrichment": "Enrichment",
    "ai": "AI",
    "email": "Outreach",
    "crm": "CRM & Webhooks",
    "routing": "Routing",
    "logic": "Logic",
    "lifecycle": "Lifecycle",
}

_CATEGORY_ORDER = ("enrichment", "ai", "email", "crm", "routing", "logic")


def _classify_node_type(node_type: str) -> str:
    return _NODE_CATEGORY_MAP.get(node_type, "lifecycle")


def _classify_automation_graph(graph_json: dict[str, Any] | None) -> dict[str, Any]:
    nodes = (graph_json or {}).get("nodes") or []
    categories_present: set[str] = set()
    node_count = 0
    for node in nodes:
        if not isinstance(node, dict):
            continue
        ntype = str(node.get("type") or "")
        cat = _classify_node_type(ntype)
        if cat != "lifecycle":
            categories_present.add(cat)
            node_count += 1
    action_cats = [c for c in _CATEGORY_ORDER if c in categories_present and c != "logic"]
    ordered_cats = [c for c in _CATEGORY_ORDER if c in categories_present]
    type_tags = [_CATEGORY_DISPLAY_LABEL[c] for c in action_cats]
    if not type_tags and "logic" in categories_present:
        type_tags = ["Logic"]
    if len(action_cats) == 1:
        primary_type = _CATEGORY_DISPLAY_LABEL[action_cats[0]]
    elif len(action_cats) >= 2:
        primary_type = "Multi-Step"
    elif "logic" in categories_present:
        primary_type = "Logic"
    else:
        primary_type = "Workflow"
    return {
        "primaryType": primary_type,
        "typeTags": type_tags,
        "categories": ordered_cats,
        "hasEmailNodes": "email" in categories_present,
        "actionNodeCount": node_count,
    }


def _pct(num: int, den: int) -> float:
    return round((num / den) * 100.0, 1) if den > 0 else 0.0


def _automation_stats(db: Session, automation_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    if not automation_ids:
        return {}
    stats: dict[uuid.UUID, dict] = {
        aid: {
            "total": 0,
            "pending": 0,
            "active": 0,
            "waiting": 0,
            "replied": 0,
            "bounced": 0,
            "suppressed": 0,
            "completed": 0,
            "failed": 0,
            "stopped": 0,
            "emailsSent": 0,
            "stepsExecuted": 0,
            "stepsEnriched": 0,
            "stepsSkipped": 0,
            "stepsFailed": 0,
            "stepsWebhooks": 0,
            "stepsBranched": 0,
            "stepsLeadUpdates": 0,
            "lastActivityAt": None,
            "nodeCounts": {},
        }
        for aid in automation_ids
    }
    rows = db.execute(
        select(
            AutomationEnrollment.automation_id,
            AutomationEnrollment.status,
            func.count(),
        )
        .where(AutomationEnrollment.automation_id.in_(automation_ids))
        .group_by(AutomationEnrollment.automation_id, AutomationEnrollment.status)
    ).all()
    for aid, st, cnt in rows:
        bucket = stats[aid]
        bucket["total"] += cnt
        if st in bucket:
            bucket[st] += cnt

    sent_rows = db.execute(
        select(AutomationMessage.automation_id, func.count())
        .where(
            AutomationMessage.automation_id.in_(automation_ids),
            AutomationMessage.direction == "outbound",
            AutomationMessage.status.in_(("sent", "replied", "bounced")),
        )
        .group_by(AutomationMessage.automation_id)
    ).all()
    for aid, cnt in sent_rows:
        stats[aid]["emailsSent"] = cnt

    step_rows = db.execute(
        select(
            AutomationStepLog.automation_id,
            AutomationStepLog.outcome,
            func.count(),
        )
        .where(
            AutomationStepLog.automation_id.in_(automation_ids),
            AutomationStepLog.node_type != "start",
        )
        .group_by(AutomationStepLog.automation_id, AutomationStepLog.outcome)
    ).all()
    for aid, outcome, cnt in step_rows:
        bucket = stats[aid]
        bucket["stepsExecuted"] += cnt
        if outcome == "enriched":
            bucket["stepsEnriched"] += cnt
        elif outcome == "skipped":
            bucket["stepsSkipped"] += cnt
        elif outcome == "failed":
            bucket["stepsFailed"] += cnt
        elif outcome == "webhook_sent":
            bucket["stepsWebhooks"] += cnt
        elif outcome.startswith("branched_") or outcome.startswith("split_"):
            bucket["stepsBranched"] += cnt
        elif outcome == "updated_lead":
            bucket["stepsLeadUpdates"] += cnt

    activity_rows = db.execute(
        select(
            AutomationStepLog.automation_id,
            func.max(AutomationStepLog.created_at),
        )
        .where(AutomationStepLog.automation_id.in_(automation_ids))
        .group_by(AutomationStepLog.automation_id)
    ).all()
    for aid, max_dt in activity_rows:
        if max_dt is not None:
            stats[aid]["lastActivityAt"] = max_dt.isoformat()

    node_rows = db.execute(
        select(
            AutomationEnrollment.automation_id,
            AutomationEnrollment.current_node_id,
            func.count(),
        )
        .where(
            AutomationEnrollment.automation_id.in_(automation_ids),
            AutomationEnrollment.current_node_id.is_not(None),
        )
        .group_by(AutomationEnrollment.automation_id, AutomationEnrollment.current_node_id)
    ).all()
    for aid, nid, cnt in node_rows:
        if nid:
            stats[aid]["nodeCounts"][nid] = cnt
    return stats


def _automation_dict(
    automation: Automation,
    lead_set: LeadSet | None,
    stat: dict[str, Any],
    *,
    include_graph: bool = False,
    validation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    classification = _classify_automation_graph(automation.graph_json)
    out: dict[str, Any] = {
        "id": str(automation.id),
        "name": automation.name,
        "description": automation.description,
        "leadSetId": str(automation.lead_set_id) if automation.lead_set_id else None,
        "leadSetName": lead_set.name if lead_set else None,
        "leadSetColor": lead_set.color if lead_set else None,
        "status": automation.status,
        "primaryType": classification["primaryType"],
        "typeTags": classification["typeTags"],
        "categories": classification["categories"],
        "hasEmailNodes": classification["hasEmailNodes"],
        "actionNodeCount": classification["actionNodeCount"],
        "autoEnrollNewLeads": automation.auto_enroll_new_leads,
        "scheduleCron": automation.schedule_cron,
        "timezone": automation.timezone,
        "sendWindow": automation.send_window_json or dict(DEFAULT_SEND_WINDOW),
        "stopOnReply": automation.stop_on_reply,
        "stopOnBounce": automation.stop_on_bounce,
        "respectSuppression": automation.respect_suppression,
        "verifyMxBeforeSend": automation.verify_mx_before_send,
        "includeUnsubscribeFooter": automation.include_unsubscribe_footer,
        "bouncePauseThresholdPct": automation.bounce_pause_threshold_pct,
        "pausedReason": automation.paused_reason,
        "nextRunAt": automation.next_run_at.isoformat() if automation.next_run_at else None,
        "lastSyncedAt": (
            automation.last_synced_at.isoformat() if automation.last_synced_at else None
        ),
        "startedAt": automation.started_at.isoformat() if automation.started_at else None,
        "pausedAt": automation.paused_at.isoformat() if automation.paused_at else None,
        "createdAt": automation.created_at.isoformat(),
        "updatedAt": automation.updated_at.isoformat(),
        "stats": stat,
    }
    if include_graph:
        out["graph"] = automation.graph_json or default_graph()
    if validation is not None:
        out["validation"] = validation
    return out


def _resolve_sample_result(
    db: Session, user: User, result_id: str | None, lead_set_id: str | None
) -> Result | None:
    user_job_ids = select(Job.id).where(Job.created_by == user.id)
    if result_id:
        rid = _parse_uuid(result_id, "resultId")
        return db.execute(
            select(Result).where(Result.id == rid, Result.job_id.in_(user_job_ids))
        ).scalar_one_or_none()
    if lead_set_id:
        ls = _get_owned_lead_set(db, lead_set_id, user)
        row = (
            db.execute(
                select(Result)
                .join(LeadSetMember, LeadSetMember.result_id == Result.id)
                .where(LeadSetMember.lead_set_id == ls.id, Result.email.is_not(None))
                .limit(1)
            )
            .scalars()
            .first()
        )
        if row:
            return row
        return (
            db.execute(
                select(Result)
                .join(LeadSetMember, LeadSetMember.result_id == Result.id)
                .where(LeadSetMember.lead_set_id == ls.id)
                .limit(1)
            )
            .scalars()
            .first()
        )
    return (
        db.execute(select(Result).where(Result.job_id.in_(user_job_ids)).limit(1))
        .scalars()
        .first()
    )


def _enqueue_tick(automation_id: uuid.UUID) -> None:
    try:
        from app.workers.tasks import run_automation_tick

        run_automation_tick.delay(str(automation_id))
    except Exception as exc:  # noqa: BLE001 -- API stays responsive even if broker is offline
        logger.warning(
            "could not enqueue automation tick",
            extra={"automation_id": str(automation_id), "error": str(exc)},
        )


def _validate_schedule_fields(cron: str | None, tz_name: str) -> str | None:
    cleaned = (cron or "").strip() or None
    if cleaned:
        try:
            validate_cadence(cleaned, tz_name)
        except InvalidCadence as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
    return cleaned


# ------------------------------------------------------------------ meta routes


@router.get("/tokens")
def list_tokens(_user: User = Depends(get_current_user)) -> dict:
    return {"tokens": TOKEN_CATALOG}


@router.get("/config")
def get_marketing_config(_user: User = Depends(get_current_user)) -> dict:
    settings = get_settings()
    return {
        "googleOAuthConfigured": google_oauth_configured(),
        "googleRedirectUri": settings.google_oauth_redirect_uri,
        "defaultDailyLimit": settings.marketing_default_daily_limit,
        "defaultMinIntervalS": settings.marketing_default_min_interval_s,
    }


# --------------------------------------------------------------- email accounts


@router.get("/accounts")
def list_email_accounts(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    accounts = (
        db.execute(
            select(EmailAccount)
            .where(EmailAccount.owner_id == user.id)
            .order_by(EmailAccount.created_at.desc())
        )
        .scalars()
        .all()
    )
    return {"items": [_account_dict(a) for a in accounts]}


@router.get("/accounts/gmail/auth-url")
def get_gmail_auth_url(
    label: str | None = Query(default=None),
    user: User = Depends(get_current_user),
) -> dict:
    if not google_oauth_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Google OAuth is not configured on the server. Set GOOGLE_OAUTH_CLIENT_ID and "
                "GOOGLE_OAUTH_CLIENT_SECRET in backend/.env, or use Gmail App Password / SMTP."
            ),
        )
    state = create_oauth_state(str(user.id), label)
    return {"url": build_auth_url(state)}


@router.get("/accounts/gmail/callback")
def gmail_oauth_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_app_db),
) -> RedirectResponse:
    settings = get_settings()
    redirect_base = settings.marketing_frontend_redirect_url

    if error:
        return RedirectResponse(f"{redirect_base}?error={quote_plus(error)}")
    if not code or not state:
        err = quote_plus("Missing OAuth code or state")
        return RedirectResponse(f"{redirect_base}?error={err}")

    try:
        state_data = decode_oauth_state(state)
        user_id = uuid.UUID(state_data["user_id"])
        tokens = exchange_code_for_tokens(code)
    except (GmailOAuthError, ValueError) as exc:
        return RedirectResponse(f"{redirect_base}?error={quote_plus(str(exc))}")

    email_addr = tokens["email"].lower()
    existing = db.execute(
        select(EmailAccount).where(
            EmailAccount.owner_id == user_id,
            EmailAccount.provider == "gmail_oauth",
            EmailAccount.email_address == email_addr,
        )
    ).scalar_one_or_none()

    now = utc_now()
    if existing:
        old_creds = {}
        try:
            old_creds = decrypt_json(existing.credentials_encrypted)
        except Exception:  # noqa: BLE001
            pass
        if not tokens.get("refresh_token") and old_creds.get("refresh_token"):
            tokens["refresh_token"] = old_creds["refresh_token"]
        existing.credentials_encrypted = encrypt_json(tokens)
        existing.status = "connected"
        existing.last_verified_at = now
        existing.last_error = None
        if not existing.sender_name and tokens.get("name"):
            existing.sender_name = tokens["name"]
        existing.updated_at = now
    else:
        db.add(
            EmailAccount(
                owner_id=user_id,
                label=state_data.get("label") or f"Gmail ({email_addr})",
                provider="gmail_oauth",
                email_address=email_addr,
                sender_name=tokens.get("name"),
                status="connected",
                credentials_encrypted=encrypt_json(tokens),
                daily_send_limit=settings.marketing_default_daily_limit,
                min_send_interval_s=settings.marketing_default_min_interval_s,
                last_verified_at=now,
            )
        )
    db.commit()
    return RedirectResponse(f"{redirect_base}?connected={quote_plus(email_addr)}")


@router.post("/accounts/smtp", status_code=status.HTTP_201_CREATED)
def create_smtp_account(
    payload: SmtpAccountCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    if payload.provider not in {"gmail_smtp", "smtp_imap"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="provider must be 'gmail_smtp' or 'smtp_imap'",
        )

    email_addr = payload.email_address.strip().lower()
    if payload.provider == "gmail_smtp":
        smtp_host = payload.smtp_host.strip() or "smtp.gmail.com"
        smtp_port = payload.smtp_port or 465
        smtp_security = (payload.smtp_security or "ssl").lower()
        imap_host = (payload.imap_host or "imap.gmail.com").strip()
        imap_port = payload.imap_port or 993
        imap_security = (payload.imap_security or "ssl").lower()
    else:
        smtp_host = payload.smtp_host.strip()
        smtp_port = payload.smtp_port
        smtp_security = payload.smtp_security.lower()
        imap_host = (payload.imap_host or "").strip()
        imap_port = payload.imap_port
        imap_security = payload.imap_security.lower()
        if not smtp_host:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="smtpHost is required",
            )

    valid_sec = {"ssl", "starttls", "none"}
    if smtp_security == "tls":
        smtp_security = "starttls"
    if imap_security == "tls":
        imap_security = "starttls"
    if smtp_security not in valid_sec:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="smtpSecurity must be 'ssl', 'starttls', or 'none'",
        )
    if imap_security not in valid_sec:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="imapSecurity must be 'ssl', 'starttls', or 'none'",
        )

    creds: dict[str, Any] = {
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_security": smtp_security,
        "smtp_username": payload.smtp_username.strip() or email_addr,
        "smtp_password": payload.smtp_password,
        "imap_host": imap_host or None,
        "imap_port": imap_port,
        "imap_security": imap_security,
        "imap_username": (payload.imap_username or "").strip()
        or payload.smtp_username.strip()
        or email_addr,
        "imap_password": payload.imap_password or payload.smtp_password,
    }

    now = utc_now()
    verified_at = None
    acc_status = "connected"
    last_error = None
    if payload.verify_on_save:
        try:
            test_smtp_connection(creds)
            if creds.get("imap_host"):
                test_imap_connection(creds)
            verified_at = now
        except MailerError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    account = EmailAccount(
        owner_id=user.id,
        label=payload.label.strip(),
        provider=payload.provider,
        email_address=email_addr,
        sender_name=(payload.sender_name or "").strip() or None,
        signature_text=payload.signature_text,
        signature_html=sanitize_signature_html(payload.signature_html),
        status=acc_status,
        credentials_encrypted=encrypt_json(creds),
        daily_send_limit=payload.daily_send_limit,
        min_send_interval_s=payload.min_send_interval_s,
        warmup_enabled=payload.warmup_enabled,
        warmup_start_limit=payload.warmup_start_limit,
        warmup_daily_increment=payload.warmup_daily_increment,
        warmup_started_at=now if payload.warmup_enabled else None,
        bounce_pause_threshold_pct=payload.bounce_pause_threshold_pct,
        last_verified_at=verified_at,
        last_error=last_error,
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return _account_dict(account)


@router.patch("/accounts/{account_id}")
def update_email_account(
    account_id: str,
    payload: EmailAccountUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    account = _get_owned_account(db, account_id, user)
    if payload.label is not None:
        account.label = payload.label.strip()
    if payload.sender_name is not None:
        account.sender_name = payload.sender_name.strip() or None
    if payload.signature_text is not None:
        account.signature_text = payload.signature_text
    if payload.signature_html is not None:
        account.signature_html = sanitize_signature_html(payload.signature_html)
    if payload.daily_send_limit is not None:
        account.daily_send_limit = payload.daily_send_limit
    if payload.min_send_interval_s is not None:
        account.min_send_interval_s = payload.min_send_interval_s
    if payload.warmup_enabled is not None:
        account.warmup_enabled = payload.warmup_enabled
        if payload.warmup_enabled and account.warmup_started_at is None:
            account.warmup_started_at = utc_now()
    if payload.warmup_start_limit is not None:
        account.warmup_start_limit = payload.warmup_start_limit
    if payload.warmup_daily_increment is not None:
        account.warmup_daily_increment = payload.warmup_daily_increment
    if payload.bounce_pause_threshold_pct is not None:
        account.bounce_pause_threshold_pct = payload.bounce_pause_threshold_pct
    if payload.status is not None:
        if payload.status not in {"connected", "disabled"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="status must be 'connected' or 'disabled'",
            )
        account.status = payload.status
        if payload.status == "connected":
            account.paused_reason = None

    if account.provider != "gmail_oauth":
        creds = decrypt_json(account.credentials_encrypted)
        changed = False
        mapping = {
            "smtp_host": payload.smtp_host,
            "smtp_port": payload.smtp_port,
            "smtp_security": payload.smtp_security,
            "smtp_username": payload.smtp_username,
            "smtp_password": payload.smtp_password,
            "imap_host": payload.imap_host,
            "imap_port": payload.imap_port,
            "imap_security": payload.imap_security,
            "imap_username": payload.imap_username,
            "imap_password": payload.imap_password,
        }
        valid_sec = {"ssl", "starttls", "none"}
        for key, value in mapping.items():
            if value is not None:
                if key in {"smtp_security", "imap_security"}:
                    norm = str(value).strip().lower()
                    if norm == "tls":
                        norm = "starttls"
                    if norm not in valid_sec:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"{key} must be 'ssl', 'starttls', or 'none'",
                        )
                    creds[key] = norm
                elif key in {"smtp_host", "smtp_username", "imap_host", "imap_username"}:
                    creds[key] = str(value).strip()
                else:
                    creds[key] = value
                changed = True
        if changed:
            account.credentials_encrypted = encrypt_json(creds)

    account.updated_at = utc_now()
    db.commit()
    return _account_dict(account)


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_email_account(
    account_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> None:
    account = _get_owned_account(db, account_id, user)
    active_autos = (
        db.execute(
            select(Automation).where(
                Automation.owner_id == user.id,
                Automation.status == "active",
            )
        )
        .scalars()
        .all()
    )
    aid_str = str(account.id)
    for auto in active_autos:
        for node in (auto.graph_json or {}).get("nodes") or []:
            if (node.get("data") or {}).get("accountId") == aid_str:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Account is used by active automation '{auto.name}'. "
                        "Pause or stop it first."
                    ),
                )
    db.delete(account)
    db.commit()


@router.post("/accounts/{account_id}/test")
def test_email_account(
    account_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    account = _get_owned_account(db, account_id, user)
    creds = decrypt_json(account.credentials_encrypted)
    checks: dict[str, str] = {}
    now = utc_now()
    try:
        if account.provider == "gmail_oauth":
            updated, refreshed = test_gmail_api_connection(creds)
            if refreshed:
                account.credentials_encrypted = encrypt_json(updated)
            checks["gmailApi"] = "ok"
        else:
            test_smtp_connection(creds)
            checks["smtp"] = "ok"
            if creds.get("imap_host"):
                test_imap_connection(creds)
                checks["imap"] = "ok"
            else:
                checks["imap"] = "skipped"
    except MailerError as exc:
        account.status = "error"
        account.last_error = str(exc)[:500]
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    account.status = "connected"
    account.last_verified_at = now
    account.last_error = None
    db.commit()
    return {"ok": True, "checks": checks, "account": _account_dict(account)}


@router.post("/accounts/{account_id}/test-send")
def test_send_email_account(
    account_id: str,
    payload: TestSendRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    account = _get_owned_account(db, account_id, user)
    body_text = payload.body_text
    if account.signature_text:
        body_text = f"{body_text}\n\n{account.signature_text}".strip()
    body_html = payload.body_html
    if body_html and account.signature_html:
        body_html = f"{body_html}<br/><br/>{account.signature_html}"

    outbound = OutboundEmail(
        to=payload.to.strip(),
        from_email=account.email_address,
        from_name=account.sender_name,
        subject=payload.subject,
        body_text=body_text,
        body_html=body_html,
    )
    try:
        res = send_for_account(db, account, outbound)
    except MailerError as exc:
        account.last_error = str(exc)[:500]
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    account.last_verified_at = utc_now()
    account.last_error = None
    db.commit()
    return {"ok": True, "messageId": res.rfc_message_id}


# -------------------------------------------------------------- email templates


@router.get("/templates")
def list_email_templates(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    items = (
        db.execute(
            select(EmailTemplate)
            .where(EmailTemplate.owner_id == user.id)
            .order_by(EmailTemplate.updated_at.desc())
        )
        .scalars()
        .all()
    )
    return {"items": [_template_dict(t) for t in items]}


@router.post("/templates", status_code=status.HTTP_201_CREATED)
def create_email_template(
    payload: EmailTemplateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    tmpl = EmailTemplate(
        owner_id=user.id,
        name=payload.name.strip(),
        description=(payload.description or "").strip() or None,
        subject=payload.subject,
        body_text=payload.body_text,
        body_html=payload.body_html,
    )
    db.add(tmpl)
    db.commit()
    db.refresh(tmpl)
    return _template_dict(tmpl)


@router.post("/templates/preview")
def preview_email_template(
    payload: PreviewTemplateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    result = _resolve_sample_result(db, user, payload.result_id, payload.lead_set_id)
    account = (
        _get_owned_account(db, payload.account_id, user) if payload.account_id else None
    )
    if result is not None:
        ctx = build_lead_context(result, account)
        lead_meta = {
            "id": str(result.id),
            "name": result.name,
            "email": extract_primary_email(result.email),
            "city": result.city,
        }
    else:
        # Fallback to example catalog values when user has no scraped leads yet
        ctx = {item["token"]: item["example"] for item in TOKEN_CATALOG}
        if account:
            ctx["sender_name"] = account.sender_name or account.email_address
            ctx["sender_email"] = account.email_address
        lead_meta = {
            "id": None,
            "name": "Sample Lead",
            "email": "sarah@acme.example",
            "city": "Austin",
        }

    body_text = render_template(payload.body_text, ctx)
    body_html = (
        render_template(payload.body_html, ctx, escape_html=True)
        if payload.body_html
        else None
    )
    if account and account.signature_text:
        body_text = f"{body_text}\n\n{account.signature_text}".strip()
    if account and body_html and account.signature_html:
        body_html = f"{body_html}<br/><br/>{account.signature_html}"

    return {
        "subject": render_template(payload.subject, ctx),
        "bodyText": body_text,
        "bodyHtml": body_html,
        "lead": lead_meta,
    }


@router.get("/templates/{template_id}")
def get_email_template(
    template_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    return _template_dict(_get_owned_template(db, template_id, user))


@router.patch("/templates/{template_id}")
def update_email_template(
    template_id: str,
    payload: EmailTemplateUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    tmpl = _get_owned_template(db, template_id, user)
    if payload.name is not None:
        tmpl.name = payload.name.strip()
    if payload.description is not None:
        tmpl.description = payload.description.strip() or None
    if payload.subject is not None:
        tmpl.subject = payload.subject
    if payload.body_text is not None:
        tmpl.body_text = payload.body_text
    if payload.body_html is not None:
        tmpl.body_html = payload.body_html
    tmpl.updated_at = utc_now()
    db.commit()
    return _template_dict(tmpl)


@router.delete("/templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_email_template(
    template_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> None:
    tmpl = _get_owned_template(db, template_id, user)
    db.delete(tmpl)
    db.commit()


@router.post("/templates/{template_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_email_template(
    template_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    orig = _get_owned_template(db, template_id, user)
    copy = EmailTemplate(
        owner_id=user.id,
        name=f"{orig.name} (Copy)",
        description=orig.description,
        subject=orig.subject,
        body_text=orig.body_text,
        body_html=orig.body_html,
    )
    db.add(copy)
    db.commit()
    db.refresh(copy)
    return _template_dict(copy)


# ------------------------------------------------------------------ automations


@router.get("/automations")
def list_automations(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    autos = (
        db.execute(
            select(Automation)
            .where(Automation.owner_id == user.id)
            .order_by(Automation.updated_at.desc())
        )
        .scalars()
        .all()
    )
    ls_ids = [a.lead_set_id for a in autos if a.lead_set_id]
    ls_map: dict[uuid.UUID, LeadSet] = {}
    if ls_ids:
        rows = db.execute(select(LeadSet).where(LeadSet.id.in_(ls_ids))).scalars().all()
        ls_map = {ls.id: ls for ls in rows}

    stats_map = _automation_stats(db, [a.id for a in autos])
    items = [
        _automation_dict(
            a,
            ls_map.get(a.lead_set_id) if a.lead_set_id else None,
            stats_map.get(a.id, {}),
        )
        for a in autos
    ]

    active_auto_ids = {a.id for a in autos if a.status == "active"}
    auto_ids = [a.id for a in autos]
    unique_enrolled = 0
    if auto_ids:
        unique_enrolled = (
            db.scalar(
                select(func.count(func.distinct(AutomationEnrollment.result_id))).where(
                    AutomationEnrollment.automation_id.in_(auto_ids)
                )
            )
            or 0
        )
    total_running = sum(
        s["pending"] + s["active"] + s["waiting"]
        for aid, s in stats_map.items()
        if aid in active_auto_ids
    )
    total_inactive_queued = sum(
        s["pending"] + s["active"] + s["waiting"]
        for aid, s in stats_map.items()
        if aid not in active_auto_ids
    )
    summary = {
        "activeAutomations": len(active_auto_ids),
        "pausedAutomations": sum(1 for a in autos if a.status == "paused"),
        "totalAutomations": len(autos),
        "totalEnrolled": sum(s["total"] for s in stats_map.values()),
        "uniqueEnrolled": unique_enrolled,
        "totalRunning": total_running,
        "totalInactiveQueued": total_inactive_queued,
        "totalCompleted": sum(s["completed"] for s in stats_map.values()),
        "totalFailed": sum(s["failed"] for s in stats_map.values()),
        "totalStopped": sum(s["stopped"] for s in stats_map.values()),
        "totalStepsExecuted": sum(s["stepsExecuted"] for s in stats_map.values()),
        "totalEnriched": sum(s["stepsEnriched"] for s in stats_map.values()),
        "totalSent": sum(s["emailsSent"] for s in stats_map.values()),
        "totalReplied": sum(s["replied"] for s in stats_map.values()),
        "totalBounced": sum(s["bounced"] for s in stats_map.values()),
    }
    return {"items": items, "summary": summary}


@router.post("/automations", status_code=status.HTTP_201_CREATED)
def create_automation(
    payload: CreateAutomationRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    ls: LeadSet | None = None
    if payload.lead_set_id:
        ls = _get_owned_lead_set(db, payload.lead_set_id, user)

    cron = _validate_schedule_fields(payload.schedule_cron, payload.timezone)
    next_run = next_run_after(cron, payload.timezone, utc_now()) if cron else None

    auto = Automation(
        owner_id=user.id,
        name=payload.name.strip(),
        description=(payload.description or "").strip() or None,
        lead_set_id=ls.id if ls else None,
        status="draft",
        graph_json=payload.graph or default_graph(),
        auto_enroll_new_leads=payload.auto_enroll_new_leads,
        schedule_cron=cron,
        timezone=payload.timezone or "UTC",
        send_window_json=payload.send_window or dict(DEFAULT_SEND_WINDOW),
        stop_on_reply=payload.stop_on_reply,
        stop_on_bounce=payload.stop_on_bounce,
        respect_suppression=payload.respect_suppression,
        verify_mx_before_send=payload.verify_mx_before_send,
        include_unsubscribe_footer=payload.include_unsubscribe_footer,
        bounce_pause_threshold_pct=payload.bounce_pause_threshold_pct,
        next_run_at=next_run,
    )
    db.add(auto)
    db.commit()
    db.refresh(auto)

    stats = _automation_stats(db, [auto.id]).get(auto.id, {})
    validation = validate_graph(
        auto.graph_json,
        _owned_accounts_map(db, user),
        has_lead_set=bool(auto.lead_set_id),
        owned_social_accounts=_owned_social_accounts_map(db, user),
    )
    return _automation_dict(auto, ls, stats, include_graph=True, validation=validation)


@router.post("/automations/pause-all")
def pause_all_automations(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    """Global Automation Kill Switch: immediately pause every active automation."""
    now = utc_now()
    active_autos = (
        db.execute(
            select(Automation).where(
                Automation.owner_id == user.id,
                Automation.status == "active",
            )
        )
        .scalars()
        .all()
    )
    for auto in active_autos:
        auto.status = "paused"
        auto.paused_at = now
        auto.paused_reason = "Paused via global Automation kill switch"
        auto.updated_at = now
    db.commit()
    return {"ok": True, "pausedCount": len(active_autos)}


@router.get("/automations/{automation_id}")
def get_automation(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    ls = db.get(LeadSet, auto.lead_set_id) if auto.lead_set_id else None
    stats = _automation_stats(db, [auto.id]).get(auto.id, {})
    validation = validate_graph(
        auto.graph_json,
        _owned_accounts_map(db, user),
        has_lead_set=bool(auto.lead_set_id),
        owned_social_accounts=_owned_social_accounts_map(db, user),
    )
    nodes_by_id, _ = index_graph(auto.graph_json or {})
    out = _automation_dict(auto, ls, stats, include_graph=True, validation=validation)
    out["nodeRuntime"] = compute_node_queue_telemetry(db, auto, nodes_by_id, utc_now())
    out["edgeQueues"] = compute_edge_queue_telemetry(db, auto)
    return out


@router.patch("/automations/{automation_id}")
def update_automation(
    automation_id: str,
    payload: UpdateAutomationRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    fields_set = payload.model_fields_set

    if payload.name is not None:
        auto.name = payload.name.strip()
    if payload.description is not None:
        auto.description = payload.description.strip() or None
    if "lead_set_id" in fields_set:
        if payload.lead_set_id:
            ls = _get_owned_lead_set(db, payload.lead_set_id, user)
            auto.lead_set_id = ls.id
        else:
            auto.lead_set_id = None
    if payload.auto_enroll_new_leads is not None:
        auto.auto_enroll_new_leads = payload.auto_enroll_new_leads
    if payload.timezone is not None:
        auto.timezone = payload.timezone
    if "schedule_cron" in fields_set:
        cron = _validate_schedule_fields(payload.schedule_cron, auto.timezone)
        auto.schedule_cron = cron
        auto.next_run_at = (
            next_run_after(cron, auto.timezone, utc_now()) if cron else None
        )
    if payload.send_window is not None:
        auto.send_window_json = payload.send_window
    if payload.stop_on_reply is not None:
        auto.stop_on_reply = payload.stop_on_reply
    if payload.stop_on_bounce is not None:
        auto.stop_on_bounce = payload.stop_on_bounce
    if payload.respect_suppression is not None:
        auto.respect_suppression = payload.respect_suppression
    if payload.verify_mx_before_send is not None:
        auto.verify_mx_before_send = payload.verify_mx_before_send
    if payload.include_unsubscribe_footer is not None:
        auto.include_unsubscribe_footer = payload.include_unsubscribe_footer
    if payload.bounce_pause_threshold_pct is not None:
        auto.bounce_pause_threshold_pct = payload.bounce_pause_threshold_pct
    if payload.graph is not None:
        auto.graph_json = payload.graph

    auto.updated_at = utc_now()
    db.commit()

    ls = db.get(LeadSet, auto.lead_set_id) if auto.lead_set_id else None
    stats = _automation_stats(db, [auto.id]).get(auto.id, {})
    validation = validate_graph(
        auto.graph_json,
        _owned_accounts_map(db, user),
        has_lead_set=bool(auto.lead_set_id),
        owned_social_accounts=_owned_social_accounts_map(db, user),
    )
    nodes_by_id, _ = index_graph(auto.graph_json or {})
    out = _automation_dict(auto, ls, stats, include_graph=True, validation=validation)
    out["nodeRuntime"] = compute_node_queue_telemetry(db, auto, nodes_by_id, utc_now())
    out["edgeQueues"] = compute_edge_queue_telemetry(db, auto)
    return out


@router.delete("/automations/{automation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_automation(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> None:
    auto = _get_owned_automation(db, automation_id, user)
    clear_automation_queue_rows(db, auto.id)
    db.execute(delete(AutomationStepLog).where(AutomationStepLog.automation_id == auto.id))
    db.execute(delete(AutomationMessage).where(AutomationMessage.automation_id == auto.id))
    db.execute(delete(AutomationEnrollment).where(AutomationEnrollment.automation_id == auto.id))
    db.delete(auto)
    db.commit()


@router.post("/automations/{automation_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_automation(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    orig = _get_owned_automation(db, automation_id, user)
    copy = Automation(
        owner_id=user.id,
        name=f"{orig.name} (Copy)",
        description=orig.description,
        lead_set_id=orig.lead_set_id,
        status="draft",
        graph_json=orig.graph_json or default_graph(),
        auto_enroll_new_leads=orig.auto_enroll_new_leads,
        schedule_cron=orig.schedule_cron,
        timezone=orig.timezone,
        send_window_json=dict(orig.send_window_json or DEFAULT_SEND_WINDOW),
        stop_on_reply=orig.stop_on_reply,
        stop_on_bounce=orig.stop_on_bounce,
        respect_suppression=orig.respect_suppression,
    )
    db.add(copy)
    db.commit()
    db.refresh(copy)
    ls = db.get(LeadSet, copy.lead_set_id) if copy.lead_set_id else None
    stats = _automation_stats(db, [copy.id]).get(copy.id, {})
    return _automation_dict(copy, ls, stats, include_graph=True)


@router.post("/automations/{automation_id}/validate")
def validate_automation_endpoint(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    return validate_graph(
        auto.graph_json,
        _owned_accounts_map(db, user),
        has_lead_set=bool(auto.lead_set_id),
        owned_social_accounts=_owned_social_accounts_map(db, user),
    )


@router.post("/automations/{automation_id}/start")
def start_automation(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    validation = validate_graph(
        auto.graph_json,
        _owned_accounts_map(db, user),
        has_lead_set=bool(auto.lead_set_id),
        owned_social_accounts=_owned_social_accounts_map(db, user),
    )
    if not validation["valid"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "invalid_graph",
                "message": validation["errors"][0]["message"],
                "errors": validation["errors"],
            },
        )
    now = utc_now()
    auto.status = "active"
    auto.started_at = auto.started_at or now
    auto.paused_at = None
    auto.paused_reason = None
    auto.updated_at = now
    enrolled = 0
    if auto.schedule_cron:
        auto.next_run_at = next_run_after(auto.schedule_cron, auto.timezone, now)
        db.commit()
    else:
        db.commit()
        enrolled = sync_enrollments(db, auto, now_utc=now)
        _enqueue_tick(auto.id)
    ls = db.get(LeadSet, auto.lead_set_id) if auto.lead_set_id else None
    stats = _automation_stats(db, [auto.id]).get(auto.id, {})
    return {
        **_automation_dict(auto, ls, stats, include_graph=True, validation=validation),
        "newlyEnrolled": enrolled,
    }


@router.post("/automations/{automation_id}/pause")
def pause_automation(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    auto.status = "paused"
    auto.paused_at = utc_now()
    db.commit()
    ls = db.get(LeadSet, auto.lead_set_id) if auto.lead_set_id else None
    stats = _automation_stats(db, [auto.id]).get(auto.id, {})
    return _automation_dict(auto, ls, stats)


@router.post("/automations/{automation_id}/resume")
def resume_automation(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    validation = validate_graph(
        auto.graph_json,
        _owned_accounts_map(db, user),
        has_lead_set=bool(auto.lead_set_id),
        owned_social_accounts=_owned_social_accounts_map(db, user),
    )
    if not validation["valid"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=validation["errors"][0]["message"],
        )
    auto.status = "active"
    auto.paused_at = None
    auto.paused_reason = None
    auto.updated_at = utc_now()
    db.commit()
    _enqueue_tick(auto.id)
    ls = db.get(LeadSet, auto.lead_set_id) if auto.lead_set_id else None
    stats = _automation_stats(db, [auto.id]).get(auto.id, {})
    return _automation_dict(auto, ls, stats)


@router.post("/automations/{automation_id}/stop")
def stop_automation(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    now = utc_now()
    auto.status = "stopped"
    auto.node_runtime_json = reset_runtime_on_stop(auto.node_runtime_json or {})
    auto.updated_at = now
    running = (
        db.execute(
            select(AutomationEnrollment).where(
                AutomationEnrollment.automation_id == auto.id,
                AutomationEnrollment.status.in_(tuple(ENROLLMENT_RUNNING_STATUSES)),
            )
        )
        .scalars()
        .all()
    )
    for enr in running:
        enr.status = "stopped"
        enr.next_execute_at = None
        enr.completed_at = now
        enr.updated_at = now
        delete_queue_row(db, enr)
    clear_automation_queue_rows(db, auto.id)
    db.commit()
    ls = db.get(LeadSet, auto.lead_set_id) if auto.lead_set_id else None
    stats = _automation_stats(db, [auto.id]).get(auto.id, {})
    return _automation_dict(auto, ls, stats)


@router.post("/automations/{automation_id}/run-now")
def run_automation_now(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    if auto.status != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Start or resume this automation before running it now",
        )
    enrolled = sync_enrollments(db, auto)
    _enqueue_tick(auto.id)
    return {"ok": True, "newlyEnrolled": enrolled}


@router.post("/automations/{automation_id}/test-node")
def test_node_email(
    automation_id: str,
    payload: TestNodeEmailRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    account = _get_owned_account(db, payload.account_id, user)
    result = _resolve_sample_result(
        db, user, payload.result_id, str(auto.lead_set_id) if auto.lead_set_id else None
    )
    if result:
        ctx = build_lead_context(result, account)
    else:
        ctx = {item["token"]: item["example"] for item in TOKEN_CATALOG}
        ctx["sender_name"] = account.sender_name or account.email_address
        ctx["sender_email"] = account.email_address

    subject = f"[TEST] {render_template(payload.subject, ctx)}"
    body_text = render_template(payload.body_text, ctx)
    body_html = (
        render_template(payload.body_html, ctx, escape_html=True)
        if payload.body_html
        else None
    )
    if account.signature_text:
        body_text = f"{body_text}\n\n{account.signature_text}".strip()
    if body_html and account.signature_html:
        body_html = f"{body_html}<br/><br/>{account.signature_html}"

    outbound = OutboundEmail(
        to=payload.to.strip(),
        from_email=account.email_address,
        from_name=account.sender_name,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
    )
    try:
        res = send_for_account(db, account, outbound)
    except MailerError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    return {"ok": True, "messageId": res.rfc_message_id, "subject": subject}


@router.get("/automations/{automation_id}/sample-leads")
def get_automation_sample_leads(
    automation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    if not auto.lead_set_id:
        return {"items": [], "totalInSet": 0, "withEmailCount": 0}

    total_in_set = (
        db.scalar(
            select(func.count())
            .select_from(LeadSetMember)
            .where(LeadSetMember.lead_set_id == auto.lead_set_id)
        )
        or 0
    )
    with_email_count = (
        db.scalar(
            select(func.count())
            .select_from(LeadSetMember)
            .join(Result, Result.id == LeadSetMember.result_id)
            .where(
                LeadSetMember.lead_set_id == auto.lead_set_id,
                Result.email.is_not(None),
                Result.email != "",
            )
        )
        or 0
    )
    rows = (
        db.execute(
            select(Result)
            .join(LeadSetMember, LeadSetMember.result_id == Result.id)
            .where(LeadSetMember.lead_set_id == auto.lead_set_id)
            .order_by(Result.email.is_(None), LeadSetMember.added_at.desc())
            .limit(25)
        )
        .scalars()
        .all()
    )
    return {
        "totalInSet": total_in_set,
        "withEmailCount": with_email_count,
        "items": [
            {
                "id": str(r.id),
                "name": r.name,
                "email": extract_primary_email(r.email),
                "city": r.city,
                "decisionMaker": r.decision_maker,
            }
            for r in rows
        ],
    }


@router.get("/automations/{automation_id}/enrollments")
def list_enrollments(
    automation_id: str,
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    stmt = (
        select(AutomationEnrollment, Result)
        .join(Result, Result.id == AutomationEnrollment.result_id)
        .where(AutomationEnrollment.automation_id == auto.id)
    )
    if status_filter and status_filter != "all":
        stmt = stmt.where(AutomationEnrollment.status == status_filter)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Result.name.ilike(like),
                AutomationEnrollment.recipient_email.ilike(like),
                Result.city.ilike(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(AutomationEnrollment.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return {
        "total": total,
        "page": page,
        "pageSize": page_size,
        "items": [
            {
                "id": str(enr.id),
                "resultId": str(enr.result_id),
                "leadName": res.name,
                "leadCity": res.city,
                "leadStatus": res.status,
                "recipientEmail": enr.recipient_email or extract_primary_email(res.email),
                "status": enr.status,
                "currentNodeId": enr.current_node_id,
                "queueState": get_queue_meta(enr).get("state"),
                "queuedBatchSeq": get_queue_meta(enr).get("batchSeq"),
                "queuedBatchId": get_queue_meta(enr).get("batchId"),
                "queueParentNodeId": get_queue_meta(enr).get("parentNodeId"),
                "nextExecuteAt": enr.next_execute_at.isoformat() if enr.next_execute_at else None,
                "attempts": enr.attempts,
                "repliedAt": enr.replied_at.isoformat() if enr.replied_at else None,
                "bouncedAt": enr.bounced_at.isoformat() if enr.bounced_at else None,
                "lastError": enr.last_error,
                "enrolledAt": enr.enrolled_at.isoformat(),
                "completedAt": enr.completed_at.isoformat() if enr.completed_at else None,
                "updatedAt": enr.updated_at.isoformat(),
            }
            for enr, res in rows
        ],
    }


@router.get("/automations/{automation_id}/enrollments/{enrollment_id}/timeline")
def get_enrollment_timeline(
    automation_id: str,
    enrollment_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    eid = _parse_uuid(enrollment_id, "enrollment id")
    enr = db.execute(
        select(AutomationEnrollment).where(
            AutomationEnrollment.id == eid,
            AutomationEnrollment.automation_id == auto.id,
        )
    ).scalar_one_or_none()
    if enr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enrollment not found")

    res = db.get(Result, enr.result_id)
    logs = (
        db.execute(
            select(AutomationStepLog)
            .where(AutomationStepLog.enrollment_id == enr.id)
            .order_by(AutomationStepLog.created_at.asc())
        )
        .scalars()
        .all()
    )
    messages = (
        db.execute(
            select(AutomationMessage)
            .where(AutomationMessage.enrollment_id == enr.id)
            .order_by(AutomationMessage.sent_at.asc())
        )
        .scalars()
        .all()
    )
    return {
        "enrollment": {
            "id": str(enr.id),
            "leadName": res.name if res else None,
            "recipientEmail": enr.recipient_email,
            "status": enr.status,
            "currentNodeId": enr.current_node_id,
            "repliedAt": enr.replied_at.isoformat() if enr.replied_at else None,
            "bouncedAt": enr.bounced_at.isoformat() if enr.bounced_at else None,
            "lastError": enr.last_error,
        },
        "steps": [
            {
                "id": str(log.id),
                "nodeId": log.node_id,
                "nodeType": log.node_type,
                "outcome": log.outcome,
                "summary": log.summary,
                "details": log.details_json,
                "createdAt": log.created_at.isoformat(),
            }
            for log in logs
        ],
        "messages": [
            {
                "id": str(m.id),
                "nodeId": m.node_id,
                "direction": m.direction,
                "channel": m.channel,
                "provider": m.provider,
                "senderEmail": m.sender_email,
                "recipientEmail": m.recipient_email,
                "recipientPhone": m.recipient_phone,
                "subject": m.subject,
                "bodyText": m.body_text,
                "bodyHtml": m.body_html,
                "status": m.status,
                "error": m.error,
                "sentAt": m.sent_at.isoformat(),
            }
            for m in messages
        ],
    }


@router.post("/automations/{automation_id}/enrollments/{enrollment_id}/stop")
def stop_enrollment(
    automation_id: str,
    enrollment_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    eid = _parse_uuid(enrollment_id, "enrollment id")
    enr = db.execute(
        select(AutomationEnrollment).where(
            AutomationEnrollment.id == eid,
            AutomationEnrollment.automation_id == auto.id,
        )
    ).scalar_one_or_none()
    if enr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enrollment not found")
    now = utc_now()
    enr.status = "stopped"
    enr.next_execute_at = None
    enr.completed_at = now
    enr.updated_at = now
    delete_queue_row(db, enr)
    db.commit()
    return {"ok": True, "status": enr.status}


@router.post("/automations/{automation_id}/enrollments/{enrollment_id}/retry")
def retry_enrollment(
    automation_id: str,
    enrollment_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    eid = _parse_uuid(enrollment_id, "enrollment id")
    enr = db.execute(
        select(AutomationEnrollment).where(
            AutomationEnrollment.id == eid,
            AutomationEnrollment.automation_id == auto.id,
        )
    ).scalar_one_or_none()
    if enr is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enrollment not found")
    now = utc_now()
    enr.status = "pending"
    enr.attempts = 0
    enr.last_error = None
    enr.completed_at = None
    enr.next_execute_at = now
    enr.updated_at = now
    upsert_queue_row(
        db,
        automation_id=auto.id,
        enrollment=enr,
        state="inbox",
        target_node_id=enr.current_node_id or "start-1",
        item_index=0,
        next_execute_at=now,
        enqueued_at=now,
        now_utc=now,
    )
    db.commit()
    if auto.status == "active":
        _enqueue_tick(auto.id)
    return {"ok": True, "status": enr.status}


@router.get("/automations/{automation_id}/nodes/{node_id}/queues")
def get_node_queues(
    automation_id: str,
    node_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    nodes_by_id, _ = index_graph(auto.graph_json or {})
    if node_id not in nodes_by_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    return inspect_node_queues(db, auto, node_id)


@router.post("/automations/{automation_id}/nodes/{node_id}/reset-cooldown")
def reset_node_cooldown(
    automation_id: str,
    node_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    nodes_by_id, _ = index_graph(auto.graph_json or {})
    if node_id not in nodes_by_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    rt_all = clone_runtime(auto)
    rt = get_node_runtime(rt_all, node_id)
    rt["cooldownUntil"] = None
    rt["cooldownCleared"] = True
    if not rt.get("paused") and not rt.get("activeBatchId"):
        rt["status"] = "idle"
    auto.node_runtime_json = rt_all
    auto.updated_at = utc_now()
    db.commit()
    if auto.status == "active":
        _enqueue_tick(auto.id)
    return {
        "ok": True,
        "nodeRuntime": compute_node_queue_telemetry(db, auto, nodes_by_id, utc_now()),
    }


@router.post("/automations/{automation_id}/nodes/{node_id}/toggle-pause")
def toggle_node_pause(
    automation_id: str,
    node_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    nodes_by_id, _ = index_graph(auto.graph_json or {})
    if node_id not in nodes_by_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    rt_all = clone_runtime(auto)
    rt = get_node_runtime(rt_all, node_id)
    next_paused = not bool(rt.get("paused"))
    rt["paused"] = next_paused
    if next_paused:
        rt["status"] = "paused"
    else:
        rt["status"] = "idle" if not rt.get("activeBatchId") else "processing"
    auto.node_runtime_json = rt_all
    auto.updated_at = utc_now()
    db.commit()
    if not next_paused and auto.status == "active":
        _enqueue_tick(auto.id)
    return {
        "ok": True,
        "paused": next_paused,
        "nodeRuntime": compute_node_queue_telemetry(db, auto, nodes_by_id, utc_now()),
    }


@router.post("/automations/{automation_id}/nodes/{node_id}/release-batch")
def release_node_stuck_batch(
    automation_id: str,
    node_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    """Wake any retrying `in_batch` items immediately and clear the cooldown gate."""
    auto = _get_owned_automation(db, automation_id, user)
    nodes_by_id, _ = index_graph(auto.graph_json or {})
    if node_id not in nodes_by_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    now = utc_now()
    q_rows = (
        db.execute(
            select(AutomationNodeQueue).where(
                AutomationNodeQueue.automation_id == auto.id,
                AutomationNodeQueue.target_node_id == node_id,
                AutomationNodeQueue.state == "in_batch",
            )
        )
        .scalars()
        .all()
    )
    released = 0
    for q_row in q_rows:
        q_row.next_execute_at = now
        q_row.updated_at = now
        enr = db.get(AutomationEnrollment, q_row.enrollment_id)
        if enr is not None:
            enr.next_execute_at = now
            enr.updated_at = now
        released += 1
    rt_all = clone_runtime(auto)
    rt = get_node_runtime(rt_all, node_id)
    rt["cooldownUntil"] = None
    rt["cooldownCleared"] = True
    if not q_rows:
        rt["activeBatchId"] = None
        rt["activeBatchSeq"] = None
        rt["activeBatchSize"] = 0
        if not rt.get("paused"):
            rt["status"] = "idle"
    auto.node_runtime_json = rt_all
    auto.updated_at = now
    db.commit()
    if auto.status == "active":
        _enqueue_tick(auto.id)
    return {
        "ok": True,
        "releasedCount": released,
        "nodeRuntime": compute_node_queue_telemetry(db, auto, nodes_by_id, now),
    }


@router.get("/automations/{automation_id}/messages")
def list_automation_messages(
    automation_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    stmt = select(AutomationMessage).where(AutomationMessage.automation_id == auto.id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        db.execute(
            stmt.order_by(AutomationMessage.sent_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    return {
        "total": total,
        "page": page,
        "pageSize": page_size,
        "items": [
            {
                "id": str(m.id),
                "enrollmentId": str(m.enrollment_id),
                "nodeId": m.node_id,
                "direction": m.direction,
                "channel": m.channel,
                "provider": m.provider,
                "senderEmail": m.sender_email,
                "recipientEmail": m.recipient_email,
                "recipientPhone": m.recipient_phone,
                "subject": m.subject,
                "status": m.status,
                "error": m.error,
                "sentAt": m.sent_at.isoformat(),
            }
            for m in rows
        ],
    }


# ------------------------------------------------ unsubscribe (public endpoints)


@router.get("/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe_get(token: str, db: Session = Depends(get_app_db)) -> HTMLResponse:
    try:
        data = decode_unsubscribe_token(token)
    except UnsubscribeTokenError:
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;padding:40px;'>"
            "<h2>Invalid or expired unsubscribe link.</h2></body></html>",
            status_code=400,
        )
    email = apply_unsubscribe(db, data)
    safe_email = html_lib.escape(email, quote=True)
    return HTMLResponse(
        "<html><body style='font-family:sans-serif;padding:40px;'>"
        f"<h2>You have been unsubscribed.</h2>"
        f"<p><strong>{safe_email}</strong> will no longer receive outreach emails.</p>"
        "</body></html>"
    )


@router.post("/unsubscribe/{token}")
def unsubscribe_post(token: str, db: Session = Depends(get_app_db)) -> dict:
    """RFC 8058 One-Click unsubscribe endpoint (`List-Unsubscribe-Post`)."""
    try:
        data = decode_unsubscribe_token(token)
    except UnsubscribeTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    email = apply_unsubscribe(db, data)
    return {"ok": True, "unsubscribed": email}


# ------------------------------------------------------- alerts & kill settings


@router.get("/settings")
def get_marketing_settings(
    _user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    return get_alert_settings(db)


@router.put("/settings")
def update_marketing_settings(
    payload: AlertSettingsRequest,
    _user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    try:
        return save_alert_settings(
            db,
            webhook_url=payload.webhook_url,
            alert_on_reply=payload.alert_on_reply,
            alert_on_account_error=payload.alert_on_account_error,
            alert_on_bounce_pause=payload.alert_on_bounce_pause,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.post("/settings/test-alert")
def test_marketing_alert_webhook(
    _user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    ok = send_marketing_alert(
        db,
        "test",
        "Test alert from Mapscrape Automation",
        {"status": "ok"},
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook alert failed or no valid webhook URL is saved",
        )
    return {"ok": True}


@router.get("/enrichment-keys")
def get_marketing_enrichment_keys(
    _user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    return get_enrichment_key_status(db)


@router.put("/enrichment-keys")
def update_marketing_enrichment_keys(
    payload: EnrichmentKeysUpdateRequest,
    _user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    fields_set = payload.model_fields_set
    valid_fields = {spec[0] for spec in ENRICHMENT_KEY_SPECS}
    for field in fields_set:
        if field in valid_fields:
            set_enrichment_key(db, field, getattr(payload, field))
    return get_enrichment_key_status(db)


# --------------------------------------------------------------- workflow simulator


@router.post("/automations/{automation_id}/simulate")
def simulate_automation(
    automation_id: str,
    payload: SimulateAutomationRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    auto = _get_owned_automation(db, automation_id, user)
    result = _resolve_sample_result(
        db, user, payload.result_id, str(auto.lead_set_id) if auto.lead_set_id else None
    )
    if result is None:
        # Synthetic sample lead when user has no leads yet
        result = Result(
            id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            name="Acme Plumbing",
            email="sarah@acme.example",
            decision_maker="Sarah Jenkins, Owner",
            city="Austin",
            state="TX",
            rating=4.8,
            website="https://acme.example",
            status="open",
        )
    return simulate_workflow(
        db,
        auto,
        result,
        simulate_replied=payload.simulate_replied,
        simulate_bounced=payload.simulate_bounced,
        simulate_ab_variant=payload.simulate_ab_variant,
    )


# ---------------------------------------------------------- unified replies inbox


@router.get("/inbox")
def list_marketing_inbox(
    unread_only: bool = Query(default=False, alias="unreadOnly"),
    channel: str | None = Query(default=None),
    q: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    stmt = (
        select(AutomationMessage, AutomationEnrollment, Automation, Result)
        .join(AutomationEnrollment, AutomationEnrollment.id == AutomationMessage.enrollment_id)
        .join(Automation, Automation.id == AutomationMessage.automation_id)
        .join(Result, Result.id == AutomationEnrollment.result_id)
        .where(
            Automation.owner_id == user.id,
            AutomationMessage.direction == "inbound",
        )
    )
    if channel and channel in {"email", "whatsapp"}:
        stmt = stmt.where(AutomationMessage.channel == channel)
    rows = db.execute(stmt.order_by(AutomationMessage.sent_at.desc()).limit(200)).all()

    items: list[dict[str, Any]] = []
    unread_count = 0
    query_l = (q or "").strip().lower()
    for msg, enr, auto, res in rows:
        is_unread = msg.read_at is None
        if is_unread:
            unread_count += 1
        if unread_only and not is_unread:
            continue
        if query_l:
            haystack = " ".join(
                [
                    res.name or "",
                    msg.sender_email or "",
                    msg.subject or "",
                    msg.body_text or "",
                    auto.name or "",
                ]
            ).lower()
            if query_l not in haystack:
                continue
        items.append(
            {
                "id": str(msg.id),
                "enrollmentId": str(enr.id),
                "automationId": str(auto.id),
                "automationName": auto.name,
                "leadName": res.name,
                "leadCity": res.city,
                "senderEmail": msg.sender_email,
                "recipientPhone": msg.recipient_phone,
                "channel": msg.channel,
                "provider": msg.provider,
                "accountId": str(msg.email_account_id) if msg.email_account_id else None,
                "subject": msg.subject,
                "bodyText": msg.body_text,
                "receivedAt": msg.sent_at.isoformat(),
                "readAt": msg.read_at.isoformat() if msg.read_at else None,
                "enrollmentStatus": enr.status,
            }
        )
    return {"items": items, "unreadCount": unread_count}


@router.post("/inbox/{message_id}/read")
def mark_inbox_message_read(
    message_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    mid = _parse_uuid(message_id, "message id")
    row = db.execute(
        select(AutomationMessage)
        .join(Automation, Automation.id == AutomationMessage.automation_id)
        .where(AutomationMessage.id == mid, Automation.owner_id == user.id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    if row.read_at is None:
        row.read_at = utc_now()
        db.commit()
    return {"ok": True, "readAt": row.read_at.isoformat()}


@router.post("/inbox/{enrollment_id}/reply")
def reply_from_inbox(
    enrollment_id: str,
    payload: InboxReplyRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    eid = _parse_uuid(enrollment_id, "enrollment id")
    row = db.execute(
        select(AutomationEnrollment, Automation)
        .join(Automation, Automation.id == AutomationEnrollment.automation_id)
        .where(AutomationEnrollment.id == eid, Automation.owner_id == user.id)
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")
    enr, auto = row

    last_msg = (
        db.execute(
            select(AutomationMessage)
            .where(AutomationMessage.enrollment_id == enr.id)
            .order_by(AutomationMessage.sent_at.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    account: EmailAccount | None = None
    if payload.account_id:
        account = _get_owned_account(db, payload.account_id, user)
    elif last_msg and last_msg.email_account_id:
        account = db.get(EmailAccount, last_msg.email_account_id)
    elif enr.last_account_id:
        account = db.get(EmailAccount, enr.last_account_id)
    if account is None or account.owner_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No sender email account found for this thread",
        )

    recipient = enr.recipient_email or (last_msg.sender_email if last_msg else None)
    if not recipient:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Lead email address missing"
        )

    base_subject = payload.subject or (last_msg.subject if last_msg else "")
    subject = (
        base_subject
        if base_subject.lower().startswith("re:")
        else f"Re: {base_subject or 'Following up'}"
    )
    body_text = payload.body_text
    if account.signature_text:
        body_text = f"{body_text}\n\n{account.signature_text}".strip()

    outbound = OutboundEmail(
        to=recipient,
        from_email=account.email_address,
        from_name=account.sender_name,
        subject=subject,
        body_text=body_text,
        in_reply_to=last_msg.rfc_message_id if last_msg else None,
        references=last_msg.rfc_message_id if last_msg else None,
        thread_id=last_msg.provider_thread_id if last_msg else None,
    )
    try:
        res = send_for_account(db, account, outbound)
    except MailerError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    now = utc_now()
    msg = AutomationMessage(
        automation_id=auto.id,
        enrollment_id=enr.id,
        node_id="inbox",
        email_account_id=account.id,
        direction="outbound",
        recipient_email=recipient,
        sender_email=account.email_address,
        subject=subject[:500],
        body_text=body_text,
        rfc_message_id=res.rfc_message_id,
        in_reply_to=outbound.in_reply_to,
        provider_message_id=res.provider_message_id,
        provider_thread_id=res.provider_thread_id,
        status="sent",
        sent_at=now,
    )
    db.add(msg)
    today = now.date()
    if account.sent_today_date != today:
        account.sent_today_date = today
        account.sent_today_count = 1
    else:
        account.sent_today_count = (account.sent_today_count or 0) + 1
    account.last_sent_at = now
    db.commit()
    return {"ok": True, "messageId": str(msg.id), "rfcMessageId": res.rfc_message_id}


# ---------------------------------------------------------- analytics & funnel


@router.get("/analytics")
def get_marketing_analytics(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    autos = (
        db.execute(
            select(Automation)
            .where(Automation.owner_id == user.id)
            .order_by(Automation.updated_at.desc())
        )
        .scalars()
        .all()
    )
    auto_ids = [a.id for a in autos]
    stats_map = _automation_stats(db, auto_ids)

    now = utc_now()
    today = now.date()

    active_auto_ids = {a.id for a in autos if a.status == "active"}
    unique_enrolled = 0
    if auto_ids:
        unique_enrolled = (
            db.scalar(
                select(func.count(func.distinct(AutomationEnrollment.result_id))).where(
                    AutomationEnrollment.automation_id.in_(auto_ids)
                )
            )
            or 0
        )

    total_sent = sum(s["emailsSent"] for s in stats_map.values())
    total_replied = sum(s["replied"] for s in stats_map.values())
    total_bounced = sum(s["bounced"] for s in stats_map.values())
    total_enrolled = sum(s["total"] for s in stats_map.values())
    total_running = sum(
        s["pending"] + s["active"] + s["waiting"]
        for aid, s in stats_map.items()
        if aid in active_auto_ids
    )
    total_inactive_queued = sum(
        s["pending"] + s["active"] + s["waiting"]
        for aid, s in stats_map.items()
        if aid not in active_auto_ids
    )
    total_completed = sum(s["completed"] for s in stats_map.values())
    total_failed_enr = sum(s["failed"] for s in stats_map.values())
    total_stopped = sum(s["stopped"] for s in stats_map.values())
    total_suppressed = sum(s["suppressed"] for s in stats_map.values())
    total_steps = sum(s["stepsExecuted"] for s in stats_map.values())
    total_steps_failed = sum(s["stepsFailed"] for s in stats_map.values())
    total_steps_enriched = sum(s["stepsEnriched"] for s in stats_map.values())
    total_steps_skipped = sum(s["stepsSkipped"] for s in stats_map.values())
    total_steps_webhooks = sum(s["stepsWebhooks"] for s in stats_map.values())
    total_steps_branched = sum(s["stepsBranched"] for s in stats_map.values())
    total_steps_lead_updates = sum(s["stepsLeadUpdates"] for s in stats_map.values())
    total_steps_succeeded = max(0, total_steps - total_steps_failed)

    # Track how many automations include each workflow category
    cat_flows: dict[str, int] = {c: 0 for c in _CATEGORY_ORDER}
    per_automation: list[dict[str, Any]] = []
    for auto in autos:
        st = stats_map.get(auto.id, {})
        cls = _classify_automation_graph(auto.graph_json)
        for cat in cls["categories"]:
            cat_flows[cat] = cat_flows.get(cat, 0) + 1
        enrolled = st.get("total", 0)
        raw_queued = st.get("pending", 0) + st.get("active", 0) + st.get("waiting", 0)
        is_active = auto.status == "active"
        running = raw_queued if is_active else 0
        queued_inactive = 0 if is_active else raw_queued
        completed = st.get("completed", 0)
        failed = st.get("failed", 0)
        sent = st.get("emailsSent", 0)
        replied = st.get("replied", 0)
        bounced = st.get("bounced", 0)
        per_automation.append(
            {
                "id": str(auto.id),
                "name": auto.name,
                "status": auto.status,
                "primaryType": cls["primaryType"],
                "typeTags": cls["typeTags"],
                "hasEmailNodes": cls["hasEmailNodes"],
                "enrolled": enrolled,
                "running": running,
                "queuedInactive": queued_inactive,
                "completed": completed,
                "failed": failed,
                "stopped": st.get("stopped", 0),
                "suppressed": st.get("suppressed", 0),
                "stepsExecuted": st.get("stepsExecuted", 0),
                "stepsEnriched": st.get("stepsEnriched", 0),
                "stepsFailed": st.get("stepsFailed", 0),
                "completionRatePct": _pct(completed, enrolled),
                "failureRatePct": _pct(failed, enrolled),
                "lastActivityAt": st.get("lastActivityAt"),
                "sent": sent,
                "replied": replied,
                "bounced": bounced,
                "replyRatePct": _pct(replied, sent),
                "bounceRatePct": _pct(bounced, sent),
                "pausedReason": auto.paused_reason,
            }
        )

    # Step outcomes, node performance, category step counts & 14-day timeline
    outcome_counts: dict[str, int] = {}
    node_perf_map: dict[str, dict[str, Any]] = {}
    cat_steps: dict[str, dict[str, int]] = {
        c: {"runs": 0, "failed": 0, "enriched": 0} for c in _CATEGORY_ORDER
    }

    day_keys = [(today - timedelta(days=offset)).isoformat() for offset in range(13, -1, -1)]
    daily_map: dict[str, dict[str, Any]] = {
        dk: {
            "date": dk,
            "total": 0,
            "enriched": 0,
            "emailsSent": 0,
            "actions": 0,
            "failed": 0,
        }
        for dk in day_keys
    }

    if auto_ids:
        # Aggregated outcomes & per-node stats
        step_agg_rows = db.execute(
            select(
                AutomationStepLog.node_type,
                AutomationStepLog.outcome,
                func.count(),
            )
            .where(
                AutomationStepLog.automation_id.in_(auto_ids),
                AutomationStepLog.node_type != "start",
            )
            .group_by(AutomationStepLog.node_type, AutomationStepLog.outcome)
        ).all()
        for ntype, outcome, cnt in step_agg_rows:
            outcome_counts[outcome] = outcome_counts.get(outcome, 0) + cnt
            cat = _classify_node_type(ntype)
            if cat in cat_steps:
                cat_steps[cat]["runs"] += cnt
                if outcome == "failed":
                    cat_steps[cat]["failed"] += cnt
                elif outcome == "enriched":
                    cat_steps[cat]["enriched"] += cnt

            entry = node_perf_map.setdefault(
                ntype,
                {
                    "nodeType": ntype,
                    "category": cat,
                    "categoryLabel": _CATEGORY_DISPLAY_LABEL.get(cat, cat.title()),
                    "runs": 0,
                    "enriched": 0,
                    "skipped": 0,
                    "failed": 0,
                },
            )
            entry["runs"] += cnt
            if outcome == "enriched":
                entry["enriched"] += cnt
            elif outcome == "skipped":
                entry["skipped"] += cnt
            elif outcome == "failed":
                entry["failed"] += cnt

        # 14-day daily execution timeline (DB-agnostic Python bucketing)
        since_dt = datetime.combine(today - timedelta(days=13), datetime.min.time())
        recent_rows = db.execute(
            select(
                AutomationStepLog.created_at,
                AutomationStepLog.outcome,
            ).where(
                AutomationStepLog.automation_id.in_(auto_ids),
                AutomationStepLog.node_type != "start",
                AutomationStepLog.created_at >= since_dt,
            )
        ).all()
        for created_at, outcome in recent_rows:
            if created_at is None:
                continue
            dk = created_at.date().isoformat()
            bucket = daily_map.get(dk)
            if bucket is None:
                continue
            bucket["total"] += 1
            if outcome == "failed":
                bucket["failed"] += 1
            elif outcome == "enriched":
                bucket["enriched"] += 1
            elif outcome == "sent":
                bucket["emailsSent"] += 1
            else:
                bucket["actions"] += 1

    step_outcomes = [
        {
            "outcome": outcome,
            "count": count,
            "pct": _pct(count, total_steps),
        }
        for outcome, count in sorted(outcome_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    node_performance = []
    for entry in sorted(node_perf_map.values(), key=lambda x: (-x["runs"], x["nodeType"])):
        succeeded = max(0, entry["runs"] - entry["failed"])
        active_runs = max(0, entry["runs"] - entry["skipped"])
        active_succeeded = max(0, active_runs - entry["failed"])
        node_performance.append(
            {
                **entry,
                "succeeded": succeeded,
                "skippedPct": _pct(entry["skipped"], entry["runs"]),
                "successRatePct": _pct(succeeded, entry["runs"]),
                "activeSuccessRatePct": (
                    _pct(active_succeeded, active_runs) if active_runs > 0 else None
                ),
            }
        )

    categories = []
    for cat in _CATEGORY_ORDER:
        runs = cat_steps[cat]["runs"]
        failed = cat_steps[cat]["failed"]
        succeeded = max(0, runs - failed)
        categories.append(
            {
                "category": cat,
                "label": _CATEGORY_DISPLAY_LABEL[cat],
                "flowsCount": cat_flows.get(cat, 0),
                "runs": runs,
                "enriched": cat_steps[cat]["enriched"],
                "failed": failed,
                "successRatePct": _pct(succeeded, runs),
            }
        )

    daily_activity = [daily_map[dk] for dk in day_keys]

    # Per-account health
    accounts = (
        db.execute(select(EmailAccount).where(EmailAccount.owner_id == user.id)).scalars().all()
    )
    account_health: list[dict[str, Any]] = []
    for acc in accounts:
        sent_cnt = (
            db.scalar(
                select(func.count())
                .select_from(AutomationMessage)
                .where(
                    AutomationMessage.email_account_id == acc.id,
                    AutomationMessage.direction == "outbound",
                    AutomationMessage.status.in_(("sent", "replied", "bounced")),
                )
            )
            or 0
        )
        bounced_cnt = (
            db.scalar(
                select(func.count())
                .select_from(AutomationMessage)
                .where(
                    AutomationMessage.email_account_id == acc.id,
                    AutomationMessage.direction == "outbound",
                    AutomationMessage.status == "bounced",
                )
            )
            or 0
        )
        replied_cnt = (
            db.scalar(
                select(func.count())
                .select_from(AutomationMessage)
                .where(
                    AutomationMessage.email_account_id == acc.id,
                    AutomationMessage.direction == "outbound",
                    AutomationMessage.status == "replied",
                )
            )
            or 0
        )
        account_health.append(
            {
                "id": str(acc.id),
                "label": acc.label,
                "emailAddress": acc.email_address,
                "provider": acc.provider,
                "status": acc.status,
                "sentToday": acc.sent_today_count if acc.sent_today_date == today else 0,
                "effectiveDailyLimit": effective_daily_limit(acc, now),
                "dailySendLimit": acc.daily_send_limit,
                "warmupEnabled": acc.warmup_enabled,
                "totalSent": sent_cnt,
                "totalReplied": replied_cnt,
                "totalBounced": bounced_cnt,
                "replyRatePct": _pct(replied_cnt, sent_cnt),
                "bounceRatePct": _pct(bounced_cnt, sent_cnt),
                "pausedReason": acc.paused_reason,
            }
        )

    # A/B variant comparison across owned automations
    ab_variants: list[dict[str, Any]] = []
    if auto_ids:
        for variant in ("a", "b"):
            enrolled_v = (
                db.scalar(
                    select(func.count())
                    .select_from(AutomationEnrollment)
                    .where(
                        AutomationEnrollment.automation_id.in_(auto_ids),
                        AutomationEnrollment.variant == variant,
                    )
                )
                or 0
            )
            sent_v = (
                db.scalar(
                    select(func.count())
                    .select_from(AutomationMessage)
                    .where(
                        AutomationMessage.automation_id.in_(auto_ids),
                        AutomationMessage.direction == "outbound",
                        AutomationMessage.variant == variant,
                        AutomationMessage.status.in_(("sent", "replied", "bounced")),
                    )
                )
                or 0
            )
            replied_v = (
                db.scalar(
                    select(func.count())
                    .select_from(AutomationEnrollment)
                    .where(
                        AutomationEnrollment.automation_id.in_(auto_ids),
                        AutomationEnrollment.variant == variant,
                        AutomationEnrollment.replied_at.is_not(None),
                    )
                )
                or 0
            )
            bounced_v = (
                db.scalar(
                    select(func.count())
                    .select_from(AutomationEnrollment)
                    .where(
                        AutomationEnrollment.automation_id.in_(auto_ids),
                        AutomationEnrollment.variant == variant,
                        AutomationEnrollment.bounced_at.is_not(None),
                    )
                )
                or 0
            )
            if enrolled_v or sent_v:
                ab_variants.append(
                    {
                        "variant": variant.upper(),
                        "enrolled": enrolled_v,
                        "sent": sent_v,
                        "replied": replied_v,
                        "bounced": bounced_v,
                        "replyRatePct": _pct(replied_v, sent_v),
                        "bounceRatePct": _pct(bounced_v, sent_v),
                    }
                )

    return {
        "overview": {
            "totalAutomations": len(autos),
            "activeAutomations": sum(1 for a in autos if a.status == "active"),
            "pausedAutomations": sum(1 for a in autos if a.status == "paused"),
            "draftAutomations": sum(1 for a in autos if a.status == "draft"),
            "totalEnrolled": total_enrolled,
            "uniqueEnrolled": unique_enrolled,
            "runningEnrollments": total_running,
            "inactiveQueuedEnrollments": total_inactive_queued,
            "completedEnrollments": total_completed,
            "failedEnrollments": total_failed_enr,
            "stoppedEnrollments": total_stopped,
            "suppressedEnrollments": total_suppressed,
            "completionRatePct": _pct(total_completed, total_enrolled),
            "failureRatePct": _pct(total_failed_enr, total_enrolled),
            "totalStepsExecuted": total_steps,
            "stepsSucceeded": total_steps_succeeded,
            "stepsFailed": total_steps_failed,
            "stepSuccessRatePct": _pct(total_steps_succeeded, total_steps),
            "stepsEnriched": total_steps_enriched,
            "stepsSkipped": total_steps_skipped,
            "stepsBranched": total_steps_branched,
            "stepsWebhooksSent": total_steps_webhooks,
            "stepsLeadUpdates": total_steps_lead_updates,
            "totalSent": total_sent,
            "totalReplied": total_replied,
            "totalBounced": total_bounced,
            "replyRatePct": _pct(total_replied, total_sent),
            "bounceRatePct": _pct(total_bounced, total_sent),
        },
        "categories": categories,
        "stepOutcomes": step_outcomes,
        "nodePerformance": node_performance,
        "dailyActivity": daily_activity,
        "automations": per_automation,
        "accounts": account_health,
        "abVariants": ab_variants,
    }
