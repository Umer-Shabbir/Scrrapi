"""User-curated Lead Sets (Lead Lists) across scraping jobs.

Many-to-many between `LeadSet` and `Result`, with strict per-Set business
deduplication enforced both in the router (keeping the newest `scraped_at`
record when two rows represent the same business) and at the database level
via a unique constraint on `(lead_set_id, dedupe_key)`.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AppBase
from app.marketing.time_utils import utc_now

LEAD_SET_COLORS = ("yellow", "blue", "green", "pink", "purple", "sand")
DEFAULT_LEAD_SET_COLOR = "yellow"


class LeadSet(AppBase):
    __tablename__ = "lead_sets"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    color: Mapped[str] = mapped_column(
        String(20), default=DEFAULT_LEAD_SET_COLOR, server_default=DEFAULT_LEAD_SET_COLOR
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now, onupdate=utc_now
    )


class LeadSetMember(AppBase):
    __tablename__ = "lead_set_members"
    __table_args__ = (
        UniqueConstraint("lead_set_id", "result_id", name="uq_lead_set_members_set_result"),
        UniqueConstraint("lead_set_id", "dedupe_key", name="uq_lead_set_members_set_dedupe"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    lead_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lead_sets.id"), index=True)
    result_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("results.id", ondelete="CASCADE"), index=True
    )
    # Deterministic normalized business identity computed via
    # app.core.lead_identity.compute_dedupe_key. Guarantees strict dedupe
    # within each Set even across concurrent requests or multiple jobs.
    dedupe_key: Mapped[str] = mapped_column(String(128), index=True)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
