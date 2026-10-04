"""SQLAlchemy models for the Marketing module.

Covers email sender accounts (Gmail OAuth, Gmail App Password, custom SMTP/IMAP)
with warmup ramp-up & bounce circuit breaker, reusable email templates, visual
outreach automations (Sender Pool rotation, A/B splits, webhooks, MX verify,
one-click unsubscribe), stateful per-lead enrollments (deduped via `dedupe_key`),
outbound/inbound/bounce email messages (with Unified Inbox `read_at`), and
append-only step execution logs.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AppBase
from app.marketing.time_utils import utc_now

EMAIL_ACCOUNT_PROVIDERS = ("gmail_oauth", "gmail_smtp", "smtp_imap")
EMAIL_ACCOUNT_STATUSES = ("connected", "error", "disabled")

AUTOMATION_STATUSES = ("draft", "active", "paused", "stopped", "completed")
ENROLLMENT_STATUSES = (
    "pending",
    "active",
    "waiting",
    "replied",
    "bounced",
    "suppressed",
    "completed",
    "failed",
    "stopped",
)
ENROLLMENT_TERMINAL_STATUSES = frozenset(
    {"replied", "bounced", "suppressed", "completed", "failed", "stopped"}
)
ENROLLMENT_RUNNING_STATUSES = frozenset({"pending", "active", "waiting"})

MESSAGE_DIRECTIONS = ("outbound", "inbound", "bounce")
MESSAGE_STATUSES = ("sent", "failed", "replied", "bounced")
MESSAGE_CHANNELS = ("email", "whatsapp")
TASK_STATUSES = ("open", "done", "skipped")
TASK_PLATFORMS = ("linkedin", "instagram", "facebook", "twitter", "other")

SOCIAL_ACCOUNT_PLATFORMS = ("facebook", "instagram", "linkedin")
SOCIAL_ACCOUNT_STATUSES = ("connected", "needs_reauth", "rate_limited", "error", "disabled")

DEFAULT_SEND_WINDOW: dict = {
    "enabled": False,
    "days": [0, 1, 2, 3, 4],  # 0=Monday .. 6=Sunday (Python weekday convention)
    "startHour": "09:00",
    "endHour": "17:00",
}


class EmailAccount(AppBase):
    __tablename__ = "email_accounts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    label: Mapped[str] = mapped_column(String(255))
    provider: Mapped[str] = mapped_column(String(30))  # gmail_oauth | gmail_smtp | smtp_imap
    email_address: Mapped[str] = mapped_column(String(255), index=True)
    sender_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    signature_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    signature_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="connected", server_default="connected")
    # Fernet-encrypted JSON payload containing OAuth tokens or SMTP/IMAP settings.
    credentials_encrypted: Mapped[str] = mapped_column(Text)

    daily_send_limit: Mapped[int] = mapped_column(Integer, default=50, server_default="50")
    min_send_interval_s: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    # Warmup ramp-up & bounce-rate circuit breaker
    warmup_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    warmup_start_limit: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    warmup_daily_increment: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    warmup_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    bounce_pause_threshold_pct: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    paused_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    sent_today_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sent_today_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_reply_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class EmailTemplate(AppBase):
    __tablename__ = "email_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    subject: Mapped[str] = mapped_column(String(500), default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    body_html: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class Automation(AppBase):
    __tablename__ = "automations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    lead_set_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("lead_sets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(
        String(20), default="draft", server_default="draft", index=True
    )
    graph_json: Mapped[dict] = mapped_column(JSON, default=dict)

    auto_enroll_new_leads: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    schedule_cron: Mapped[str | None] = mapped_column(String(100), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", server_default="UTC")
    send_window_json: Mapped[dict] = mapped_column(JSON, default=lambda: dict(DEFAULT_SEND_WINDOW))

    stop_on_reply: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    stop_on_bounce: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    respect_suppression: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    verify_mx_before_send: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    include_unsubscribe_footer: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    bounce_pause_threshold_pct: Mapped[int] = mapped_column(Integer, default=8, server_default="8")
    paused_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    rotation_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ab_counter: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Per-node batching runtime state: cooldown timestamps, active batch IDs,
    # monotonic FIFO batch sequence counters, and throughput metrics.
    node_runtime_json: Mapped[dict] = mapped_column(JSON, default=dict)

    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class AutomationEnrollment(AppBase):
    __tablename__ = "automation_enrollments"
    __table_args__ = (
        UniqueConstraint(
            "automation_id", "dedupe_key", name="uq_automation_enrollments_auto_dedupe"
        ),
        Index("ix_automation_enrollments_due", "status", "next_execute_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    automation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automations.id", ondelete="CASCADE"), index=True
    )
    result_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("results.id", ondelete="CASCADE"), index=True
    )
    dedupe_key: Mapped[str] = mapped_column(String(128))
    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    current_node_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Optional metadata for stateful nodes (e.g. Condition wait-for-reply deadlines)
    node_state_json: Mapped[dict] = mapped_column(JSON, default=dict)
    next_execute_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    replied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    bounced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    variant: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="SET NULL"), nullable=True
    )

    enrolled_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class AutomationMessage(AppBase):
    __tablename__ = "automation_messages"
    __table_args__ = (
        Index(
            "uq_auto_msg_enrollment_dir_provider_id",
            "enrollment_id",
            "direction",
            "provider_message_id",
            unique=True,
            postgresql_where=text("provider_message_id IS NOT NULL"),
            sqlite_where=text("provider_message_id IS NOT NULL"),
        ),
        Index(
            "uq_auto_msg_enrollment_dir_rfc_id",
            "enrollment_id",
            "direction",
            "rfc_message_id",
            unique=True,
            postgresql_where=text("rfc_message_id IS NOT NULL"),
            sqlite_where=text("rfc_message_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    automation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automations.id", ondelete="CASCADE"), index=True
    )
    enrollment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_enrollments.id", ondelete="CASCADE"), index=True
    )
    node_id: Mapped[str] = mapped_column(String(128))
    email_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("email_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )

    direction: Mapped[str] = mapped_column(String(20), default="outbound")
    channel: Mapped[str] = mapped_column(
        String(20), default="email", server_default="email", index=True
    )
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    recipient_phone: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    sender_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subject: Mapped[str] = mapped_column(String(500), default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    body_html: Mapped[str | None] = mapped_column(Text, nullable=True)

    rfc_message_id: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)
    in_reply_to: Mapped[str | None] = mapped_column(String(500), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(500), nullable=True)
    provider_thread_id: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)

    status: Mapped[str] = mapped_column(String(20), default="sent")
    variant: Mapped[str | None] = mapped_column(String(20), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class AutomationStepLog(AppBase):
    __tablename__ = "automation_step_logs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    automation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automations.id", ondelete="CASCADE"), index=True
    )
    enrollment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_enrollments.id", ondelete="CASCADE"), index=True
    )
    node_id: Mapped[str] = mapped_column(String(128))
    node_type: Mapped[str] = mapped_column(String(40))
    outcome: Mapped[str] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(String(500))
    details_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)


class AutomationNodeQueue(AppBase):
    """Indexed FIFO queue row backing per-node batching & parent-to-child outbox buffers.

    One row per currently running enrollment so ticks query O(batchSize) per node
    instead of scanning every enrollment JSON blob.
    """

    __tablename__ = "automation_node_queue"
    __table_args__ = (
        UniqueConstraint("enrollment_id", name="uq_automation_node_queue_enrollment"),
        Index(
            "ix_node_queue_target_fifo",
            "automation_id",
            "target_node_id",
            "state",
            "batch_seq",
            "item_index",
        ),
        Index(
            "ix_node_queue_parent_outbox",
            "automation_id",
            "parent_node_id",
            "state",
            "batch_seq",
        ),
        Index("ix_node_queue_due", "automation_id", "state", "next_execute_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    automation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automations.id", ondelete="CASCADE"), index=True
    )
    enrollment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("automation_enrollments.id", ondelete="CASCADE"), index=True
    )
    parent_node_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_node_id: Mapped[str] = mapped_column(String(128))
    source_handle: Mapped[str] = mapped_column(
        String(64), default="default", server_default="default"
    )
    # inbox | outbox | in_batch | waiting_node
    state: Mapped[str] = mapped_column(String(20), default="inbox", server_default="inbox")
    batch_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    batch_seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    item_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_execute_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    enqueued_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class FollowUpTask(AppBase):
    """Manual social DM / follow-up task created by `social_dm` automation nodes."""

    __tablename__ = "follow_up_tasks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    automation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("automations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    enrollment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("automation_enrollments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    result_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("results.id", ondelete="CASCADE"), nullable=True, index=True
    )
    node_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    assigned_to_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    platform: Mapped[str] = mapped_column(String(32), default="linkedin", server_default="linkedin")
    target_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    title: Mapped[str] = mapped_column(String(255), default="Social Follow-Up")
    message_text: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="open", server_default="open", index=True
    )

    api_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    api_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    api_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class SocialAccount(AppBase):
    """Authenticated browser session store for Facebook, Instagram, and LinkedIn scrapers.

    Stores Fernet-encrypted Playwright `storage_state` JSON only (never passwords).
    Kept separate from `email_accounts` so SMTP/IMAP/warmup/reply polling are unaffected.
    """

    __tablename__ = "social_accounts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    platform: Mapped[str] = mapped_column(String(20), index=True)  # facebook | instagram | linkedin
    label: Mapped[str] = mapped_column(String(255))
    account_handle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    profile_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="connected", server_default="connected", index=True
    )
    # Fernet-encrypted JSON payload containing Playwright storage_state (cookies + origins).
    session_encrypted: Mapped[str] = mapped_column(Text)

    daily_scrape_limit: Mapped[int] = mapped_column(Integer, default=25, server_default="25")
    min_interval_s: Mapped[int] = mapped_column(Integer, default=90, server_default="90")
    scraped_today_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    scraped_today_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    last_scraped_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
