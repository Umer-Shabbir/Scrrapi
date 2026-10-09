"""Lead Sets (Lead Lists) endpoints: explore, filter, sort, export, merge, and
split leads across multiple scraping jobs with strict per-Set deduplication.

GET    /api/lead-sets                       -> list user's Sets + summary counts
POST   /api/lead-sets                       -> create a Set (optionally seeded)
POST   /api/lead-sets/merge                 -> merge 2+ Sets into new or existing Set
GET    /api/lead-sets/facets                -> filter facet values (jobs, categories, cities...)
GET    /api/lead-sets/leads                 -> unified cross-job / per-Set lead explorer
GET    /api/lead-sets/leads/ids             -> all lead IDs matching current filters (Select All)
POST   /api/lead-sets/leads/bulk            -> bulk tag / status / suppress update
GET    /api/lead-sets/export                -> direct CSV / XLSX / KML export
GET    /api/lead-sets/{set_id}              -> Set detail + KPI metrics + job breakdown
PATCH  /api/lead-sets/{set_id}              -> update Set name / description / color
DELETE /api/lead-sets/{set_id}              -> delete Set (keeps underlying Result rows)
POST   /api/lead-sets/{set_id}/members      -> add leads (by resultIds or jobIds) w/ strict dedupe
POST   /api/lead-sets/{set_id}/members/remove -> remove leads from Set
DELETE /api/lead-sets/{set_id}/members      -> remove leads from Set (alias)
POST   /api/lead-sets/{set_id}/move         -> move leads from this Set to targetSetId
POST   /api/lead-sets/{set_id}/split        -> split selected leads into a new Set
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from collections import defaultdict
from datetime import datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, asc, delete, desc, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_app_db, get_current_user
from app.api.routers.jobs import _result_dict
from app.core.lead_identity import compute_dedupe_key, pick_newer
from app.core.runtime_settings import get_score_weights
from app.db.models.export import COLUMN_GROUPS
from app.db.models.job import Job
from app.db.models.lead_set import (
    DEFAULT_LEAD_SET_COLOR,
    LEAD_SET_COLORS,
    LeadSet,
    LeadSetMember,
)
from app.db.models.result import LEAD_STATUSES, SOCIAL_COLUMNS, Result
from app.db.models.user import User
from app.export.csv_writer import write_csv
from app.export.kml_writer import write_kml
from app.export.xlsx_writer import write_xlsx
from app.scraping.common.lead_score import lead_score

router = APIRouter()

_EXPORT_WRITERS = {
    "csv": (write_csv, "text/csv; charset=utf-8", "csv"),
    "xlsx": (
        write_xlsx,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "xlsx",
    ),
    "kml": (write_kml, "application/vnd.google-earth.kml+xml", "kml"),
}

_FILENAME_SAFE_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_ALL_SOCIAL_COLUMNS = (*SOCIAL_COLUMNS, "other_socials")
# Safety cap for synchronous direct exports from Lead Sets to prevent OOM.
MAX_DIRECT_EXPORT_ROWS = 25_000

# Strict allowlist for custom column filter rules (`filters` JSON query param).
# Maps wire field key -> (field_type, model_column_name_or_None).
_FILTER_FIELDS: dict[str, tuple[str, str | None]] = {
    "name": ("text", "name"),
    "category": ("text", "category"),
    "address": ("text", "address"),
    "city": ("text", "city"),
    "state": ("text", "state"),
    "country": ("text", "country"),
    "zip_code": ("text", "zip_code"),
    "phone": ("text", "phone"),
    "mobile_phone": ("text", "mobile_phone"),
    "email": ("text", "email"),
    "website": ("text", "website"),
    "decision_maker": ("text", "decision_maker"),
    "status": ("text", "status"),
    "sentiment_label": ("text", "sentiment_label"),
    "pain_points": ("text", "pain_points"),
    "ai_icebreaker": ("text", "ai_icebreaker"),
    "tags": ("text", "tags"),
    "tech_stack": ("text", "tech_stack"),
    "phone_source": ("text", "phone_source"),
    "email_source": ("text", "email_source"),
    "facebook": ("text", "facebook"),
    "instagram": ("text", "instagram"),
    "linkedin": ("text", "linkedin"),
    "twitter": ("text", "twitter"),
    "youtube": ("text", "youtube"),
    "tiktok": ("text", "tiktok"),
    "whatsapp": ("text", "whatsapp"),
    "other_socials": ("text", "other_socials"),
    "socials": ("socials", None),
    "job_name": ("job_text", "name"),
    "job_source": ("job_text", "source"),
    "rating": ("number", "rating"),
    "reviews_count": ("number", "reviews_count"),
    "sentiment_score": ("number", "sentiment_score"),
    "score": ("score", None),
    "latitude": ("number", "latitude"),
    "longitude": ("number", "longitude"),
    "is_unclaimed": ("boolean", "is_unclaimed"),
    "suppressed": ("boolean", "suppressed"),
    "scraped_at": ("date", "scraped_at"),
}

_OPS_BY_TYPE: dict[str, set[str]] = {
    "text": {
        "is_empty",
        "is_not_empty",
        "contains",
        "not_contains",
        "equals",
        "not_equals",
        "starts_with",
        "ends_with",
    },
    "job_text": {
        "is_empty",
        "is_not_empty",
        "contains",
        "not_contains",
        "equals",
        "not_equals",
        "starts_with",
        "ends_with",
    },
    "socials": {"is_empty", "is_not_empty", "contains", "not_contains"},
    "number": {"is_empty", "is_not_empty", "eq", "neq", "gt", "gte", "lt", "lte"},
    "score": {"eq", "neq", "gt", "gte", "lt", "lte"},
    "boolean": {"is_true", "is_false", "is_empty", "is_not_empty"},
    "date": {"is_empty", "is_not_empty", "after", "before", "on"},
}

_VALUELESS_OPS = {"is_empty", "is_not_empty", "is_true", "is_false"}


# --------------------------------------------------------------------- schemas


class CreateLeadSetRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    color: str = DEFAULT_LEAD_SET_COLOR
    result_ids: list[str] = Field(default_factory=list, alias="resultIds")
    job_ids: list[str] = Field(default_factory=list, alias="jobIds")


class UpdateLeadSetRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    color: str | None = None


class AddMembersRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    result_ids: list[str] = Field(default_factory=list, alias="resultIds")
    job_ids: list[str] = Field(default_factory=list, alias="jobIds")


class RemoveMembersRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    result_ids: list[str] = Field(min_length=1, alias="resultIds")


class MoveMembersRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    result_ids: list[str] = Field(min_length=1, alias="resultIds")
    target_set_id: str = Field(alias="targetSetId")


class SplitSetRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    color: str = DEFAULT_LEAD_SET_COLOR
    result_ids: list[str] = Field(min_length=1, alias="resultIds")
    remove_from_source: bool = Field(default=True, alias="removeFromSource")


class MergeSetsRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    source_set_ids: list[str] = Field(min_length=2, alias="sourceSetIds")
    target_set_id: str | None = Field(default=None, alias="targetSetId")
    new_name: str | None = Field(default=None, alias="newName", max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    color: str = DEFAULT_LEAD_SET_COLOR
    delete_sources: bool = Field(default=False, alias="deleteSources")


class BulkLeadUpdateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    result_ids: list[str] = Field(min_length=1, alias="resultIds")
    status: str | None = None
    suppressed: bool | None = None
    add_tags: list[str] | None = Field(default=None, alias="addTags")
    remove_tags: list[str] | None = Field(default=None, alias="removeTags")
    set_tags: list[str] | None = Field(default=None, alias="setTags")


# --------------------------------------------------------------- static routes


@router.get("/")
def list_lead_sets(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    sets = (
        db.execute(
            select(LeadSet)
            .where(LeadSet.owner_id == user.id)
            .order_by(LeadSet.updated_at.desc(), LeadSet.created_at.desc())
        )
        .scalars()
        .all()
    )

    set_ids = [s.id for s in sets]
    counts: dict[uuid.UUID, int] = {}
    if set_ids:
        rows = db.execute(
            select(LeadSetMember.lead_set_id, func.count())
            .where(LeadSetMember.lead_set_id.in_(set_ids))
            .group_by(LeadSetMember.lead_set_id)
        ).all()
        counts = dict(rows)

    user_job_ids = select(Job.id).where(Job.created_by == user.id)
    all_leads_count = (
        db.scalar(select(func.count()).select_from(Result).where(Result.job_id.in_(user_job_ids)))
        or 0
    )
    jobs_count = (
        db.scalar(select(func.count()).select_from(Job).where(Job.created_by == user.id)) or 0
    )
    assigned_count = (
        db.scalar(
            select(func.count(func.distinct(LeadSetMember.result_id)))
            .join(LeadSet, LeadSet.id == LeadSetMember.lead_set_id)
            .where(LeadSet.owner_id == user.id)
        )
        or 0
    )
    unassigned_count = max(0, all_leads_count - assigned_count)

    return {
        "items": [_lead_set_dict(s, counts.get(s.id, 0)) for s in sets],
        "summary": {
            "allLeadsCount": all_leads_count,
            "unassignedCount": unassigned_count,
            "setsCount": len(sets),
            "jobsCount": jobs_count,
        },
    }


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_lead_set(
    payload: CreateLeadSetRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    color = _validate_color(payload.color)
    name = payload.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="name must not be empty",
        )

    lead_set = LeadSet(
        owner_id=user.id,
        name=name,
        description=(payload.description or "").strip() or None,
        color=color,
    )
    db.add(lead_set)
    db.flush()

    stats = {"added": 0, "skippedDuplicates": 0, "replacedOlder": 0, "totalCount": 0}
    if payload.result_ids or payload.job_ids:
        candidates = _load_owned_candidates(db, user, payload.result_ids, payload.job_ids)
        stats = _add_results_deduped(db, lead_set, candidates)
    else:
        db.commit()

    return {**_lead_set_dict(lead_set, stats["totalCount"]), "mergeStats": stats}


@router.post("/merge")
def merge_lead_sets(
    payload: MergeSetsRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    source_uuids = _unique_uuids(payload.source_set_ids, "sourceSetIds")
    if len(source_uuids) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="select at least two distinct source sets to merge",
        )

    sources = [_get_owned_set(db, str(sid), user) for sid in source_uuids]

    if payload.target_set_id:
        target = _get_owned_set(db, payload.target_set_id, user)
    else:
        new_name = (payload.new_name or "").strip()
        if not new_name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="newName is required when creating a merged set",
            )
        target = LeadSet(
            owner_id=user.id,
            name=new_name,
            description=(payload.description or "").strip() or None,
            color=_validate_color(payload.color),
        )
        db.add(target)
        db.flush()

    candidate_rows = (
        db.execute(
            select(Result)
            .join(LeadSetMember, LeadSetMember.result_id == Result.id)
            .where(LeadSetMember.lead_set_id.in_(source_uuids))
        )
        .scalars()
        .all()
    )
    stats = _add_results_deduped(db, target, candidate_rows)

    deleted_count = 0
    if payload.delete_sources:
        for src in sources:
            if src.id == target.id:
                continue
            db.execute(delete(LeadSetMember).where(LeadSetMember.lead_set_id == src.id))
            db.delete(src)
            deleted_count += 1
        db.commit()

    return {
        "targetSet": _lead_set_dict(target, stats["totalCount"]),
        "mergeStats": stats,
        "deletedSources": deleted_count,
    }


@router.get("/facets")
def get_lead_facets(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
    set_id: str | None = Query(default=None),
) -> dict:
    user_job_ids = select(Job.id).where(Job.created_by == user.id)

    # All user's jobs with lead counts (for the Import modal and Job filter)
    job_rows = (
        db.execute(
            select(
                Job.id,
                Job.name,
                Job.source,
                Job.status,
                Job.created_at,
                func.count(Result.id),
            )
            .outerjoin(Result, Result.job_id == Job.id)
            .where(Job.created_by == user.id)
            .group_by(Job.id)
            .order_by(Job.created_at.desc())
        )
        .all()
    )

    jobs = [
        {
            "id": str(jid),
            "name": jname,
            "source": jsource,
            "status": jstatus,
            "createdAt": jcreated.isoformat(),
            "leadsCount": count,
        }
        for jid, jname, jsource, jstatus, jcreated, count in job_rows
    ]

    # Distinct facet values scoped to the active view
    scoped = select(Result).where(Result.job_id.in_(user_job_ids))
    scoped = _apply_set_scope(db, scoped, user, set_id)
    scoped_sub = scoped.subquery()

    def _distinct_nonempty(col_name: str, limit: int = 200) -> list[str]:
        col = getattr(scoped_sub.c, col_name)
        rows = db.execute(
            select(col)
            .where(col.is_not(None), col != "")
            .distinct()
            .order_by(col)
            .limit(limit)
        ).scalars().all()
        return [r for r in rows if r]

    raw_tags = db.execute(
        select(scoped_sub.c.tags)
        .where(scoped_sub.c.tags.is_not(None), scoped_sub.c.tags != "")
        .limit(10_000)
    ).scalars().all()
    tag_set: set[str] = set()
    for raw in raw_tags:
        for t in (raw or "").split(","):
            cleaned = t.strip()
            if cleaned:
                tag_set.add(cleaned)

    return {
        "jobs": jobs,
        "categories": _distinct_nonempty("category"),
        "cities": _distinct_nonempty("city"),
        "states": _distinct_nonempty("state"),
        "tags": sorted(tag_set)[:200],
        "sentiments": ["Positive", "Neutral", "Mixed", "Negative"],
        "statuses": list(LEAD_STATUSES),
    }


@router.get("/by-lead/{result_id}")
def get_lead_sets_for_lead(
    result_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    """Return every Set owned by the user plus which ones contain `result_id`."""
    rid = _parse_uuid(result_id, "result id")
    user_job_ids = select(Job.id).where(Job.created_by == user.id)
    result = db.execute(
        select(Result).where(Result.id == rid, Result.job_id.in_(user_job_ids))
    ).scalar_one_or_none()
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="lead not found")

    all_sets = (
        db.execute(
            select(LeadSet).where(LeadSet.owner_id == user.id).order_by(LeadSet.name)
        )
        .scalars()
        .all()
    )
    member_set_ids = set(
        db.execute(
            select(LeadSetMember.lead_set_id)
            .join(LeadSet, LeadSet.id == LeadSetMember.lead_set_id)
            .where(LeadSet.owner_id == user.id, LeadSetMember.result_id == result.id)
        )
        .scalars()
        .all()
    )
    return {
        "memberSetIds": [str(sid) for sid in member_set_ids],
        "sets": [
            {"id": str(s.id), "name": s.name, "color": s.color}
            for s in all_sets
            if s.id in member_set_ids
        ],
        "allSets": [{"id": str(s.id), "name": s.name, "color": s.color} for s in all_sets],
    }


@router.get("/leads")
def list_leads(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
    set_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    job_ids: str | None = Query(default=None),
    category: str | None = Query(default=None),
    city: str | None = Query(default=None),
    state: str | None = Query(default=None),
    zip_code: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    sentiment: str | None = Query(default=None),
    has_email: bool | None = Query(default=None),
    has_phone: bool | None = Query(default=None),
    has_mobile: bool | None = Query(default=None),
    has_website: bool | None = Query(default=None),
    has_address: bool | None = Query(default=None),
    has_decision_maker: bool | None = Query(default=None),
    has_socials: bool | None = Query(default=None),
    is_unclaimed: bool | None = Query(default=None),
    suppressed: str = Query(default="include"),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    min_reviews: int | None = Query(default=None, ge=0),
    tag: str | None = Query(default=None),
    scraped_after: str | None = Query(default=None),
    scraped_before: str | None = Query(default=None),
    filters: str | None = Query(default=None),
    sort_by: str = Query(default="scraped_at"),
    sort_dir: str = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
) -> dict:
    match_mode, rules = _parse_filter_spec(filters)
    needs_py_rules = any(r["field"] == "score" for r in rules)

    stmt = _build_filtered_leads_query(
        db,
        user=user,
        set_id=set_id,
        q=q,
        job_ids=job_ids,
        category=category,
        city=city,
        state=state,
        zip_code=zip_code,
        status_filter=status_filter,
        sentiment=sentiment,
        has_email=has_email,
        has_phone=has_phone,
        has_mobile=has_mobile,
        has_website=has_website,
        has_address=has_address,
        has_decision_maker=has_decision_maker,
        has_socials=has_socials,
        is_unclaimed=is_unclaimed,
        suppressed=suppressed,
        min_rating=min_rating,
        min_reviews=min_reviews,
        tag=tag,
        scraped_after=scraped_after,
        scraped_before=scraped_before,
        match_mode=match_mode,
        rules=[] if (needs_py_rules and match_mode == "any") else rules,
    )

    weights = get_score_weights(db)
    direction_desc = sort_dir.lower() != "asc"

    if sort_by == "score" or needs_py_rules:
        if needs_py_rules and match_mode == "any":
            ordered_stmt = (
                _apply_sort(stmt, sort_by, direction_desc)
                if sort_by != "score"
                else stmt.order_by(Result.scraped_at.desc())
            )
            all_rows = db.execute(ordered_stmt).scalars().all()
            all_rows = _apply_py_rules(db, user, all_rows, match_mode, rules, weights)
        elif needs_py_rules:
            ordered_stmt = (
                _apply_sort(stmt, sort_by, direction_desc)
                if sort_by != "score"
                else stmt.order_by(Result.scraped_at.desc())
            )
            all_rows = db.execute(ordered_stmt).scalars().all()
            score_rules = [r for r in rules if r["field"] == "score"]
            all_rows = _apply_py_rules(db, user, all_rows, "all", score_rules, weights)
        else:
            all_rows = db.execute(stmt.order_by(Result.scraped_at.desc())).scalars().all()

        total = len(all_rows)
        offset = (page - 1) * page_size
        if sort_by == "score":
            scored = [
                (lead_score(r, weights)["value"], r.scraped_at or datetime.min, r)
                for r in all_rows
            ]
            scored.sort(key=lambda item: (item[0], item[1]), reverse=direction_desc)
            page_rows = [item[2] for item in scored[offset : offset + page_size]]
        else:
            page_rows = all_rows[offset : offset + page_size]
    else:
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        ordered_stmt = _apply_sort(stmt, sort_by, direction_desc)
        page_rows = (
            db.execute(ordered_stmt.offset((page - 1) * page_size).limit(page_size))
            .scalars()
            .all()
        )

    items = _enrich_result_rows(db, user, page_rows, weights)
    return {
        "items": items,
        "total": total,
        "page": page,
        "pageSize": page_size,
    }


@router.get("/leads/ids")
def list_lead_ids(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
    set_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    job_ids: str | None = Query(default=None),
    category: str | None = Query(default=None),
    city: str | None = Query(default=None),
    state: str | None = Query(default=None),
    zip_code: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    sentiment: str | None = Query(default=None),
    has_email: bool | None = Query(default=None),
    has_phone: bool | None = Query(default=None),
    has_mobile: bool | None = Query(default=None),
    has_website: bool | None = Query(default=None),
    has_address: bool | None = Query(default=None),
    has_decision_maker: bool | None = Query(default=None),
    has_socials: bool | None = Query(default=None),
    is_unclaimed: bool | None = Query(default=None),
    suppressed: str = Query(default="include"),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    min_reviews: int | None = Query(default=None, ge=0),
    tag: str | None = Query(default=None),
    scraped_after: str | None = Query(default=None),
    scraped_before: str | None = Query(default=None),
    filters: str | None = Query(default=None),
    limit: int = Query(default=50000, ge=1, le=100000),
) -> dict:
    """Return every lead ID matching the current filter (used for Select All across pages)."""
    match_mode, rules = _parse_filter_spec(filters)
    needs_py_rules = any(r["field"] == "score" for r in rules)

    stmt = _build_filtered_leads_query(
        db,
        user=user,
        set_id=set_id,
        q=q,
        job_ids=job_ids,
        category=category,
        city=city,
        state=state,
        zip_code=zip_code,
        status_filter=status_filter,
        sentiment=sentiment,
        has_email=has_email,
        has_phone=has_phone,
        has_mobile=has_mobile,
        has_website=has_website,
        has_address=has_address,
        has_decision_maker=has_decision_maker,
        has_socials=has_socials,
        is_unclaimed=is_unclaimed,
        suppressed=suppressed,
        min_rating=min_rating,
        min_reviews=min_reviews,
        tag=tag,
        scraped_after=scraped_after,
        scraped_before=scraped_before,
        match_mode=match_mode,
        rules=[] if (needs_py_rules and match_mode == "any") else rules,
    )

    if needs_py_rules:
        weights = get_score_weights(db)
        rows = db.execute(stmt).scalars().all()
        if match_mode == "any":
            matched = _apply_py_rules(db, user, rows, match_mode, rules, weights)
        else:
            score_rules = [r for r in rules if r["field"] == "score"]
            matched = _apply_py_rules(db, user, rows, "all", score_rules, weights)
        total = len(matched)
        ids = [str(r.id) for r in matched[:limit]]
    else:
        subq = stmt.subquery()
        total = db.scalar(select(func.count()).select_from(subq)) or 0
        raw_ids = db.execute(select(subq.c.id).limit(limit)).scalars().all()
        ids = [str(rid) for rid in raw_ids]

    return {
        "ids": ids,
        "total": total,
        "truncated": total > limit,
    }


@router.post("/leads/bulk")
def bulk_update_leads(
    payload: BulkLeadUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    if payload.status is not None and payload.status not in LEAD_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"status must be one of {', '.join(LEAD_STATUSES)}",
        )

    results = _load_owned_candidates(db, user, payload.result_ids, [])
    if not results:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no matching leads found")

    add_clean = [t.strip() for t in (payload.add_tags or []) if t.strip()]
    remove_clean = {t.strip().lower() for t in (payload.remove_tags or []) if t.strip()}
    set_clean = (
        [t.strip() for t in payload.set_tags if t.strip()]
        if payload.set_tags is not None
        else None
    )

    for r in results:
        if payload.status is not None:
            r.status = payload.status
        if payload.suppressed is not None:
            r.suppressed = payload.suppressed

        if set_clean is not None:
            r.tags = ", ".join(dict.fromkeys(set_clean)) or None
        elif add_clean or remove_clean:
            current = [t.strip() for t in (r.tags or "").split(",") if t.strip()]
            existing_lower = {t.lower() for t in current}
            updated = [t for t in current if t.lower() not in remove_clean]
            for t in add_clean:
                if t.lower() not in existing_lower:
                    updated.append(t)
                    existing_lower.add(t.lower())
            r.tags = ", ".join(updated) or None

    db.commit()
    return {"updated": len(results)}


@router.get("/export")
def export_leads(
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
    format: str = Query(default="csv"),
    columns: str | None = Query(default=None),
    result_ids: str | None = Query(default=None),
    set_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    job_ids: str | None = Query(default=None),
    category: str | None = Query(default=None),
    city: str | None = Query(default=None),
    state: str | None = Query(default=None),
    zip_code: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    sentiment: str | None = Query(default=None),
    has_email: bool | None = Query(default=None),
    has_phone: bool | None = Query(default=None),
    has_mobile: bool | None = Query(default=None),
    has_website: bool | None = Query(default=None),
    has_address: bool | None = Query(default=None),
    has_decision_maker: bool | None = Query(default=None),
    has_socials: bool | None = Query(default=None),
    is_unclaimed: bool | None = Query(default=None),
    suppressed: str = Query(default="include"),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    min_reviews: int | None = Query(default=None, ge=0),
    tag: str | None = Query(default=None),
    scraped_after: str | None = Query(default=None),
    scraped_before: str | None = Query(default=None),
    filters: str | None = Query(default=None),
    sort_by: str = Query(default="scraped_at"),
    sort_dir: str = Query(default="desc"),
) -> FileResponse:
    if format not in _EXPORT_WRITERS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="format must be one of: csv, xlsx, kml",
        )

    col_groups: list[str] | None = None
    if columns:
        col_groups = [c.strip() for c in columns.split(",") if c.strip()]
        unknown = [g for g in col_groups if g not in COLUMN_GROUPS]
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"unknown column group(s): {', '.join(unknown)}",
            )

    if result_ids:
        raw_ids = [rid.strip() for rid in result_ids.split(",") if rid.strip()]
        if len(raw_ids) > MAX_DIRECT_EXPORT_ROWS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Export exceeds {MAX_DIRECT_EXPORT_ROWS:,} row safety limit; "
                    "narrow your filters or select specific leads."
                ),
            )
        rows = _load_owned_candidates(db, user, raw_ids, [])
    else:
        match_mode, rules = _parse_filter_spec(filters)
        needs_py_rules = any(r["field"] == "score" for r in rules)
        stmt = _build_filtered_leads_query(
            db,
            user=user,
            set_id=set_id,
            q=q,
            job_ids=job_ids,
            category=category,
            city=city,
            state=state,
            zip_code=zip_code,
            status_filter=status_filter,
            sentiment=sentiment,
            has_email=has_email,
            has_phone=has_phone,
            has_mobile=has_mobile,
            has_website=has_website,
            has_address=has_address,
            has_decision_maker=has_decision_maker,
            has_socials=has_socials,
            is_unclaimed=is_unclaimed,
            suppressed=suppressed,
            min_rating=min_rating,
            min_reviews=min_reviews,
            tag=tag,
            scraped_after=scraped_after,
            scraped_before=scraped_before,
            match_mode=match_mode,
            rules=[] if (needs_py_rules and match_mode == "any") else rules,
        )
        direction_desc = sort_dir.lower() != "asc"
        if sort_by == "score" or needs_py_rules:
            weights = get_score_weights(db)
            ordered_stmt = (
                stmt if sort_by == "score" else _apply_sort(stmt, sort_by, direction_desc)
            )
            all_rows = (
                db.execute(ordered_stmt.limit(MAX_DIRECT_EXPORT_ROWS + 1)).scalars().all()
            )
            if len(all_rows) > MAX_DIRECT_EXPORT_ROWS:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=(
                        f"Export exceeds {MAX_DIRECT_EXPORT_ROWS:,} row safety limit; "
                        "narrow your filters or select specific leads."
                    ),
                )
            if needs_py_rules:
                if match_mode == "any":
                    all_rows = _apply_py_rules(db, user, all_rows, match_mode, rules, weights)
                else:
                    score_rules = [r for r in rules if r["field"] == "score"]
                    all_rows = _apply_py_rules(db, user, all_rows, "all", score_rules, weights)
            if sort_by == "score":
                all_rows.sort(
                    key=lambda r: (lead_score(r, weights)["value"], r.scraped_at or datetime.min),
                    reverse=direction_desc,
                )
            rows = all_rows
        else:
            rows = (
                db.execute(
                    _apply_sort(stmt, sort_by, direction_desc).limit(MAX_DIRECT_EXPORT_ROWS + 1)
                )
                .scalars()
                .all()
            )
            if len(rows) > MAX_DIRECT_EXPORT_ROWS:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=(
                        f"Export exceeds {MAX_DIRECT_EXPORT_ROWS:,} row safety limit; "
                        "narrow your filters or select specific leads."
                    ),
                )

    label = "all-leads"
    if set_id == "unassigned":
        label = "unassigned-leads"
    elif set_id:
        lead_set = _get_owned_set(db, set_id, user)
        label = _FILENAME_SAFE_RE.sub("-", lead_set.name.strip().lower()).strip("-") or "lead-set"

    writer, media_type, ext = _EXPORT_WRITERS[format]
    fd, tmp_path = tempfile.mkstemp(prefix="leadset_", suffix=f".{ext}")
    os.close(fd)
    try:
        writer(rows, tmp_path, columns=col_groups)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise

    background_tasks.add_task(_safe_unlink, tmp_path)
    return FileResponse(
        tmp_path,
        media_type=media_type,
        filename=f"{label}.{ext}",
    )


# --------------------------------------------------------------- dynamic routes


@router.get("/{set_id}")
def get_lead_set(
    set_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    lead_set = _get_owned_set(db, set_id, user)
    rows = (
        db.execute(
            select(Result, Job.name)
            .join(LeadSetMember, LeadSetMember.result_id == Result.id)
            .join(Job, Job.id == Result.job_id)
            .where(LeadSetMember.lead_set_id == lead_set.id)
        )
        .all()
    )

    total = len(rows)
    with_email = sum(1 for r, _ in rows if r.email)
    with_phone = sum(1 for r, _ in rows if r.phone)
    with_mobile = sum(1 for r, _ in rows if r.mobile_phone)
    with_website = sum(1 for r, _ in rows if r.website)
    with_dm = sum(1 for r, _ in rows if r.decision_maker)
    unclaimed = sum(1 for r, _ in rows if r.is_unclaimed)
    ratings = [r.rating for r, _ in rows if r.rating is not None]
    avg_rating = round(sum(ratings) / len(ratings), 2) if ratings else None

    job_counts: dict[str, dict] = {}
    for r, job_name in rows:
        key = str(r.job_id)
        if key not in job_counts:
            job_counts[key] = {"jobId": key, "jobName": job_name, "count": 0}
        job_counts[key]["count"] += 1

    return {
        **_lead_set_dict(lead_set, total),
        "stats": {
            "total": total,
            "withEmail": with_email,
            "withPhone": with_phone,
            "withMobile": with_mobile,
            "withWebsite": with_website,
            "withDecisionMaker": with_dm,
            "unclaimed": unclaimed,
            "avgRating": avg_rating,
            "jobBreakdown": sorted(
                job_counts.values(), key=lambda x: x["count"], reverse=True
            ),
        },
    }


@router.patch("/{set_id}")
def update_lead_set(
    set_id: str,
    payload: UpdateLeadSetRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    lead_set = _get_owned_set(db, set_id, user)
    if payload.name is not None:
        clean_name = payload.name.strip()
        if not clean_name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="name must not be empty",
            )
        lead_set.name = clean_name
    if payload.description is not None:
        lead_set.description = payload.description.strip() or None
    if payload.color is not None:
        lead_set.color = _validate_color(payload.color)
    lead_set.updated_at = datetime.utcnow()
    db.commit()

    count = _set_member_count(db, lead_set.id)
    return _lead_set_dict(lead_set, count)


@router.delete("/{set_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lead_set(
    set_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> None:
    lead_set = _get_owned_set(db, set_id, user)
    db.execute(delete(LeadSetMember).where(LeadSetMember.lead_set_id == lead_set.id))
    db.delete(lead_set)
    db.commit()


@router.post("/{set_id}/members")
def add_members(
    set_id: str,
    payload: AddMembersRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    lead_set = _get_owned_set(db, set_id, user)
    if not payload.result_ids and not payload.job_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="provide resultIds or jobIds",
        )
    candidates = _load_owned_candidates(db, user, payload.result_ids, payload.job_ids)
    stats = _add_results_deduped(db, lead_set, candidates)
    return {"set": _lead_set_dict(lead_set, stats["totalCount"]), **stats}


@router.post("/{set_id}/members/remove")
def remove_members_post(
    set_id: str,
    payload: RemoveMembersRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    return _remove_members_impl(db, set_id, payload, user)


@router.delete("/{set_id}/members")
def remove_members_delete(
    set_id: str,
    payload: RemoveMembersRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    return _remove_members_impl(db, set_id, payload, user)


@router.post("/{set_id}/move")
def move_members(
    set_id: str,
    payload: MoveMembersRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    source = _get_owned_set(db, set_id, user)
    target = _get_owned_set(db, payload.target_set_id, user)
    if source.id == target.id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="source and target sets must differ",
        )

    result_uuids = _unique_uuids(payload.result_ids, "resultIds")
    candidates = (
        db.execute(
            select(Result)
            .join(LeadSetMember, LeadSetMember.result_id == Result.id)
            .where(
                LeadSetMember.lead_set_id == source.id,
                LeadSetMember.result_id.in_(result_uuids),
            )
        )
        .scalars()
        .all()
    )
    if not candidates:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="none of the selected leads belong to the source set",
        )

    stats = _add_results_deduped(db, target, candidates)
    moved_ids = [r.id for r in candidates]
    removed = (
        db.execute(
            delete(LeadSetMember).where(
                LeadSetMember.lead_set_id == source.id,
                LeadSetMember.result_id.in_(moved_ids),
            )
        ).rowcount
        or 0
    )
    source.updated_at = datetime.utcnow()
    db.commit()

    return {
        "sourceSet": _lead_set_dict(source, _set_member_count(db, source.id)),
        "targetSet": _lead_set_dict(target, stats["totalCount"]),
        "removedFromSource": removed,
        **stats,
    }


@router.post("/{set_id}/split", status_code=status.HTTP_201_CREATED)
def split_set(
    set_id: str,
    payload: SplitSetRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    source = _get_owned_set(db, set_id, user)
    name = payload.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="name must not be empty",
        )
    color = _validate_color(payload.color)

    result_uuids = _unique_uuids(payload.result_ids, "resultIds")
    candidates = (
        db.execute(
            select(Result)
            .join(LeadSetMember, LeadSetMember.result_id == Result.id)
            .where(
                LeadSetMember.lead_set_id == source.id,
                LeadSetMember.result_id.in_(result_uuids),
            )
        )
        .scalars()
        .all()
    )
    if not candidates:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="none of the selected leads belong to the source set",
        )

    new_set = LeadSet(
        owner_id=user.id,
        name=name,
        description=(payload.description or "").strip() or None,
        color=color,
    )
    db.add(new_set)
    db.flush()

    stats = _add_results_deduped(db, new_set, candidates)

    removed = 0
    if payload.remove_from_source:
        moved_ids = [r.id for r in candidates]
        removed = (
            db.execute(
                delete(LeadSetMember).where(
                    LeadSetMember.lead_set_id == source.id,
                    LeadSetMember.result_id.in_(moved_ids),
                )
            ).rowcount
            or 0
        )
        source.updated_at = datetime.utcnow()
        db.commit()

    return {
        "newSet": _lead_set_dict(new_set, stats["totalCount"]),
        "sourceSet": _lead_set_dict(source, _set_member_count(db, source.id)),
        "removedFromSource": removed,
        **stats,
    }


# --------------------------------------------------------------------- helpers


def _remove_members_impl(
    db: Session, set_id: str, payload: RemoveMembersRequest, user: User
) -> dict:
    lead_set = _get_owned_set(db, set_id, user)
    result_uuids = _unique_uuids(payload.result_ids, "resultIds")
    removed = (
        db.execute(
            delete(LeadSetMember).where(
                LeadSetMember.lead_set_id == lead_set.id,
                LeadSetMember.result_id.in_(result_uuids),
            )
        ).rowcount
        or 0
    )
    lead_set.updated_at = datetime.utcnow()
    db.commit()
    total = _set_member_count(db, lead_set.id)
    return {
        "set": _lead_set_dict(lead_set, total),
        "removed": removed,
        "totalCount": total,
    }


def _validate_color(color: str) -> str:
    clean = (color or "").strip().lower()
    if clean not in LEAD_SET_COLORS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"color must be one of {', '.join(LEAD_SET_COLORS)}",
        )
    return clean


def _parse_uuid(raw: str, label: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"invalid {label}: {raw!r}",
        ) from exc


def _unique_uuids(values: list[str], label: str) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for raw in values:
        uid = _parse_uuid(raw, label)
        if uid not in seen:
            seen.add(uid)
            out.append(uid)
    return out


def _get_owned_set(db: Session, set_id: str, user: User) -> LeadSet:
    uid = _parse_uuid(set_id, "set id")
    lead_set = db.get(LeadSet, uid)
    if lead_set is None or lead_set.owner_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="lead set not found")
    return lead_set


def _set_member_count(db: Session, set_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(LeadSetMember)
            .where(LeadSetMember.lead_set_id == set_id)
        )
        or 0
    )


def _load_owned_candidates(
    db: Session,
    user: User,
    result_ids: list[str],
    job_ids: list[str],
) -> list[Result]:
    user_job_ids = select(Job.id).where(Job.created_by == user.id)
    found: dict[uuid.UUID, Result] = {}

    if result_ids:
        r_uuids = _unique_uuids(result_ids, "resultIds")
        rows = (
            db.execute(
                select(Result).where(Result.id.in_(r_uuids), Result.job_id.in_(user_job_ids))
            )
            .scalars()
            .all()
        )
        for r in rows:
            found[r.id] = r

    if job_ids:
        j_uuids = _unique_uuids(job_ids, "jobIds")
        rows = (
            db.execute(
                select(Result).where(Result.job_id.in_(j_uuids), Result.job_id.in_(user_job_ids))
            )
            .scalars()
            .all()
        )
        for r in rows:
            found[r.id] = r

    return list(found.values())


def _add_results_deduped(
    db: Session, lead_set: LeadSet, candidates: list[Result]
) -> dict[str, int]:
    """Strictly deduplicate candidates against each other and existing Set members.

    When two results share the same normalized business identity (`dedupe_key`),
    always keep the newer `scraped_at` record.
    """
    existing_rows = db.execute(
        select(LeadSetMember, Result)
        .join(Result, Result.id == LeadSetMember.result_id)
        .where(LeadSetMember.lead_set_id == lead_set.id)
    ).all()

    by_dedupe: dict[str, tuple[LeadSetMember, Result]] = {
        member.dedupe_key: (member, res) for member, res in existing_rows
    }

    # First collapse incoming candidates among themselves by dedupe_key,
    # keeping only the newest scrape per unique business.
    best_incoming: dict[str, Result] = {}
    intra_skipped = 0
    for cand in candidates:
        key = compute_dedupe_key(cand)
        prev = best_incoming.get(key)
        if prev is None:
            best_incoming[key] = cand
        else:
            intra_skipped += 1
            if pick_newer(cand, prev):
                best_incoming[key] = cand

    added = 0
    replaced_older = 0
    skipped_duplicates = intra_skipped

    now = datetime.utcnow()
    for key, cand in best_incoming.items():
        existing = by_dedupe.get(key)
        if existing is None:
            db.add(
                LeadSetMember(
                    lead_set_id=lead_set.id,
                    result_id=cand.id,
                    dedupe_key=key,
                    added_at=now,
                )
            )
            added += 1
        else:
            member, existing_res = existing
            if existing_res.id == cand.id:
                skipped_duplicates += 1
            elif pick_newer(cand, existing_res):
                member.result_id = cand.id
                member.added_at = now
                replaced_older += 1
            else:
                skipped_duplicates += 1

    lead_set.updated_at = now
    db.commit()

    total = _set_member_count(db, lead_set.id)
    return {
        "added": added,
        "skippedDuplicates": skipped_duplicates,
        "replacedOlder": replaced_older,
        "totalCount": total,
    }


def _apply_set_scope(db: Session, stmt, user: User, set_id: str | None):
    if not set_id or set_id == "all":
        return stmt
    if set_id == "unassigned":
        assigned_ids = (
            select(LeadSetMember.result_id)
            .join(LeadSet, LeadSet.id == LeadSetMember.lead_set_id)
            .where(LeadSet.owner_id == user.id)
        )
        return stmt.where(~Result.id.in_(assigned_ids))
    lead_set = _get_owned_set(db, set_id, user)
    member_ids = select(LeadSetMember.result_id).where(LeadSetMember.lead_set_id == lead_set.id)
    return stmt.where(Result.id.in_(member_ids))


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        return dt.replace(tzinfo=None)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"invalid date: {raw!r}",
        ) from exc


def _parse_filter_spec(raw: str | None) -> tuple[str, list[dict]]:
    """Parse & validate the JSON `filters` query parameter.

    Expected shape: `{"match": "all" | "any", "rules": [{"field": ..., "op": ..., "value": ...}]}`.
    """
    if not raw or not raw.strip():
        return "all", []
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="filters must be valid JSON",
        ) from exc
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="filters must be a JSON object",
        )
    match_mode = str(data.get("match", "all")).strip().lower()
    if match_mode not in ("all", "any"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="filters.match must be 'all' or 'any'",
        )
    raw_rules = data.get("rules", [])
    if not isinstance(raw_rules, list):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="filters.rules must be a list",
        )

    parsed: list[dict] = []
    for item in raw_rules:
        if not isinstance(item, dict):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="each filter rule must be an object",
            )
        field = str(item.get("field", "")).strip()
        op = str(item.get("op", "")).strip().lower()
        value = item.get("value")

        meta = _FILTER_FIELDS.get(field)
        if meta is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"unknown filter field: {field!r}",
            )
        ftype, _ = meta
        if op not in _OPS_BY_TYPE[ftype]:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"unsupported operator {op!r} for field {field!r}",
            )

        if op in _VALUELESS_OPS:
            parsed.append({"field": field, "op": op, "value": None})
            continue

        if ftype in ("number", "score"):
            if value is None or str(value).strip() == "":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"filter rule for {field!r} requires a numeric value",
                )
            try:
                num_val = float(value)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"invalid numeric value for {field!r}: {value!r}",
                ) from exc
            parsed.append({"field": field, "op": op, "value": num_val})
        elif ftype == "date":
            sval = str(value or "").strip()
            if not sval:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"filter rule for {field!r} requires a date value",
                )
            _parse_iso_dt(sval)  # validate
            parsed.append({"field": field, "op": op, "value": sval})
        else:
            sval = str(value or "").strip()
            if not sval:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"filter rule for {field!r} requires a value",
                )
            parsed.append({"field": field, "op": op, "value": sval})

    return match_mode, parsed


def _sql_text_clause(col, op: str, value: str | None):
    if op == "is_empty":
        return or_(col.is_(None), func.trim(col) == "")
    if op == "is_not_empty":
        return and_(col.is_not(None), func.trim(col) != "")
    val = (value or "").strip()
    if op == "contains":
        return col.ilike(f"%{val}%")
    if op == "not_contains":
        return or_(col.is_(None), ~col.ilike(f"%{val}%"))
    if op == "equals":
        return func.lower(func.trim(col)) == val.lower()
    if op == "not_equals":
        return or_(col.is_(None), func.lower(func.trim(col)) != val.lower())
    if op == "starts_with":
        return col.ilike(f"{val}%")
    if op == "ends_with":
        return col.ilike(f"%{val}")
    return None


def _sql_clause_for_rule(rule: dict, user: User):
    field = rule["field"]
    op = rule["op"]
    value = rule["value"]
    ftype, col_name = _FILTER_FIELDS[field]

    if ftype == "text":
        return _sql_text_clause(getattr(Result, col_name), op, value)

    if ftype == "job_text":
        jcol = getattr(Job, col_name)
        matching_jobs = select(Job.id).where(
            Job.created_by == user.id,
            _sql_text_clause(jcol, op, value),
        )
        return Result.job_id.in_(matching_jobs)

    if ftype == "socials":
        cols = [getattr(Result, c) for c in _ALL_SOCIAL_COLUMNS]
        if op == "is_empty":
            return and_(*(or_(c.is_(None), func.trim(c) == "") for c in cols))
        if op == "is_not_empty":
            return or_(*(and_(c.is_not(None), func.trim(c) != "") for c in cols))
        pat = f"%{(value or '').strip()}%"
        if op == "contains":
            return or_(*(c.ilike(pat) for c in cols))
        if op == "not_contains":
            return and_(*(or_(c.is_(None), ~c.ilike(pat)) for c in cols))

    if ftype == "number":
        col = getattr(Result, col_name)
        if op == "is_empty":
            return col.is_(None)
        if op == "is_not_empty":
            return col.is_not(None)
        if op == "eq":
            return col == value
        if op == "neq":
            return or_(col.is_(None), col != value)
        if op == "gt":
            return and_(col.is_not(None), col > value)
        if op == "gte":
            return and_(col.is_not(None), col >= value)
        if op == "lt":
            return and_(col.is_not(None), col < value)
        if op == "lte":
            return and_(col.is_not(None), col <= value)

    if ftype == "boolean":
        col = getattr(Result, col_name)
        if op == "is_true":
            return col.is_(True)
        if op == "is_false":
            return or_(col.is_(False), col.is_(None))
        if op == "is_empty":
            return col.is_(None)
        if op == "is_not_empty":
            return col.is_not(None)

    if ftype == "date":
        col = getattr(Result, col_name)
        if op == "is_empty":
            return col.is_(None)
        if op == "is_not_empty":
            return col.is_not(None)
        raw_date = str(value).strip()
        is_date_only = len(raw_date) == 10 and "T" not in raw_date
        dt = _parse_iso_dt(raw_date)
        assert dt is not None
        if op == "after":
            return and_(col.is_not(None), col >= dt)
        if op == "before":
            end_dt = dt + timedelta(days=1) - timedelta(microseconds=1) if is_date_only else dt
            return and_(col.is_not(None), col <= end_dt)
        if op == "on":
            start_day = dt.replace(hour=0, minute=0, second=0, microsecond=0)
            next_day = start_day + timedelta(days=1)
            return and_(col.is_not(None), col >= start_day, col < next_day)

    return None


def _py_match_text(raw: str | None, op: str, value: str | None) -> bool:
    s = (raw or "").strip()
    if op == "is_empty":
        return s == ""
    if op == "is_not_empty":
        return s != ""
    target = (value or "").strip().lower()
    sl = s.lower()
    if op == "contains":
        return target in sl
    if op == "not_contains":
        return target not in sl
    if op == "equals":
        return sl == target
    if op == "not_equals":
        return sl != target
    if op == "starts_with":
        return sl.startswith(target)
    if op == "ends_with":
        return sl.endswith(target)
    return False


def _py_matches_rule(
    row: Result,
    rule: dict,
    weights: dict[str, int],
    jobs_by_id: dict[uuid.UUID, tuple[str | None, str | None]],
) -> bool:
    field = rule["field"]
    op = rule["op"]
    value = rule["value"]
    ftype, col_name = _FILTER_FIELDS[field]

    if ftype == "text":
        return _py_match_text(getattr(row, col_name), op, value)

    if ftype == "job_text":
        jname, jsource = jobs_by_id.get(row.job_id, (None, None))
        val = jname if col_name == "name" else jsource
        return _py_match_text(val, op, value)

    if ftype == "socials":
        vals = [(getattr(row, c) or "").strip() for c in _ALL_SOCIAL_COLUMNS]
        if op == "is_empty":
            return all(v == "" for v in vals)
        if op == "is_not_empty":
            return any(v != "" for v in vals)
        target = (value or "").strip().lower()
        if op == "contains":
            return any(target in v.lower() for v in vals if v)
        if op == "not_contains":
            return all(target not in v.lower() for v in vals if v)
        return False

    if ftype == "score" or ftype == "number":
        num = lead_score(row, weights)["value"] if ftype == "score" else getattr(row, col_name)
        if op == "is_empty":
            return num is None
        if op == "is_not_empty":
            return num is not None
        if op == "neq":
            return num is None or float(num) != float(value)
        if num is None:
            return False
        fnum = float(num)
        fval = float(value)
        if op == "eq":
            return fnum == fval
        if op == "gt":
            return fnum > fval
        if op == "gte":
            return fnum >= fval
        if op == "lt":
            return fnum < fval
        if op == "lte":
            return fnum <= fval
        return False

    if ftype == "boolean":
        b = getattr(row, col_name)
        if op == "is_true":
            return b is True
        if op == "is_false":
            return b is not True
        if op == "is_empty":
            return b is None
        if op == "is_not_empty":
            return b is not None
        return False

    if ftype == "date":
        dt_val: datetime | None = getattr(row, col_name)
        if op == "is_empty":
            return dt_val is None
        if op == "is_not_empty":
            return dt_val is not None
        if dt_val is None:
            return False
        raw_date = str(value).strip()
        is_date_only = len(raw_date) == 10 and "T" not in raw_date
        dt = _parse_iso_dt(raw_date)
        assert dt is not None
        if op == "after":
            return dt_val >= dt
        if op == "before":
            end_dt = dt + timedelta(days=1) - timedelta(microseconds=1) if is_date_only else dt
            return dt_val <= end_dt
        if op == "on":
            start_day = dt.replace(hour=0, minute=0, second=0, microsecond=0)
            next_day = start_day + timedelta(days=1)
            return start_day <= dt_val < next_day

    return False


def _apply_py_rules(
    db: Session,
    user: User,
    rows: list[Result],
    match_mode: str,
    rules: list[dict],
    weights: dict[str, int],
) -> list[Result]:
    if not rules or not rows:
        return rows
    needs_jobs = any(_FILTER_FIELDS[r["field"]][0] == "job_text" for r in rules)
    jobs_by_id: dict[uuid.UUID, tuple[str | None, str | None]] = {}
    if needs_jobs:
        jrows = db.execute(
            select(Job.id, Job.name, Job.source).where(Job.created_by == user.id)
        ).all()
        jobs_by_id = {jid: (jname, jsource) for jid, jname, jsource in jrows}

    if match_mode == "any":
        return [
            row
            for row in rows
            if any(_py_matches_rule(row, r, weights, jobs_by_id) for r in rules)
        ]
    return [
        row
        for row in rows
        if all(_py_matches_rule(row, r, weights, jobs_by_id) for r in rules)
    ]


def _build_filtered_leads_query(
    db: Session,
    *,
    user: User,
    set_id: str | None,
    q: str | None,
    job_ids: str | None,
    category: str | None,
    city: str | None,
    state: str | None,
    zip_code: str | None,
    status_filter: str | None,
    sentiment: str | None,
    has_email: bool | None,
    has_phone: bool | None,
    has_mobile: bool | None,
    has_website: bool | None,
    has_address: bool | None,
    has_decision_maker: bool | None,
    has_socials: bool | None,
    is_unclaimed: bool | None,
    suppressed: str,
    min_rating: float | None,
    min_reviews: int | None,
    tag: str | None,
    scraped_after: str | None,
    scraped_before: str | None,
    match_mode: str = "all",
    rules: list[dict] | None = None,
):
    user_job_ids = select(Job.id).where(Job.created_by == user.id)
    stmt = select(Result).where(Result.job_id.in_(user_job_ids))
    stmt = _apply_set_scope(db, stmt, user, set_id)

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Result.name.ilike(pattern),
                Result.category.ilike(pattern),
                Result.address.ilike(pattern),
                Result.city.ilike(pattern),
                Result.state.ilike(pattern),
                Result.zip_code.ilike(pattern),
                Result.email.ilike(pattern),
                Result.phone.ilike(pattern),
                Result.mobile_phone.ilike(pattern),
                Result.website.ilike(pattern),
                Result.decision_maker.ilike(pattern),
                Result.tags.ilike(pattern),
                Result.pain_points.ilike(pattern),
            )
        )

    if job_ids and job_ids.strip():
        parsed_jobs = _unique_uuids(
            [j.strip() for j in job_ids.split(",") if j.strip()], "job_ids"
        )
        if parsed_jobs:
            stmt = stmt.where(Result.job_id.in_(parsed_jobs))

    if category and category.strip():
        stmt = stmt.where(Result.category.ilike(f"%{category.strip()}%"))
    if city and city.strip():
        stmt = stmt.where(Result.city.ilike(f"%{city.strip()}%"))
    if state and state.strip():
        stmt = stmt.where(Result.state.ilike(f"%{state.strip()}%"))
    if zip_code and zip_code.strip():
        stmt = stmt.where(Result.zip_code.ilike(f"%{zip_code.strip()}%"))
    if status_filter and status_filter.strip():
        stmt = stmt.where(Result.status == status_filter.strip().lower())
    if sentiment and sentiment.strip():
        stmt = stmt.where(Result.sentiment_label.ilike(sentiment.strip()))
    if tag and tag.strip():
        stmt = stmt.where(Result.tags.ilike(f"%{tag.strip()}%"))

    for flag, col in (
        (has_email, Result.email),
        (has_phone, Result.phone),
        (has_mobile, Result.mobile_phone),
        (has_website, Result.website),
        (has_address, Result.address),
        (has_decision_maker, Result.decision_maker),
    ):
        if flag is True:
            stmt = stmt.where(col.is_not(None), func.trim(col) != "")
        elif flag is False:
            stmt = stmt.where(or_(col.is_(None), func.trim(col) == ""))

    if has_socials is True:
        social_cols = [getattr(Result, col) for col in _ALL_SOCIAL_COLUMNS]
        stmt = stmt.where(or_(*(and_(c.is_not(None), func.trim(c) != "") for c in social_cols)))
    elif has_socials is False:
        social_cols = [getattr(Result, col) for col in _ALL_SOCIAL_COLUMNS]
        stmt = stmt.where(and_(*(or_(c.is_(None), func.trim(c) == "") for c in social_cols)))

    if is_unclaimed is True:
        stmt = stmt.where(Result.is_unclaimed.is_(True))
    elif is_unclaimed is False:
        stmt = stmt.where(or_(Result.is_unclaimed.is_(False), Result.is_unclaimed.is_(None)))

    sup = (suppressed or "include").lower()
    if sup == "exclude":
        stmt = stmt.where(Result.suppressed.is_(False))
    elif sup == "only":
        stmt = stmt.where(Result.suppressed.is_(True))

    if min_rating is not None:
        stmt = stmt.where(Result.rating.is_not(None), Result.rating >= min_rating)
    if min_reviews is not None:
        stmt = stmt.where(Result.reviews_count.is_not(None), Result.reviews_count >= min_reviews)

    after_dt = _parse_iso_dt(scraped_after)
    if after_dt is not None:
        stmt = stmt.where(Result.scraped_at >= after_dt)
    before_dt = _parse_iso_dt(scraped_before)
    if before_dt is not None:
        is_date_only = (
            bool(scraped_before)
            and len(scraped_before.strip()) == 10
            and "T" not in scraped_before
        )
        end_dt = (
            before_dt + timedelta(days=1) - timedelta(microseconds=1)
            if is_date_only
            else before_dt
        )
        stmt = stmt.where(Result.scraped_at <= end_dt)

    if rules:
        clauses = []
        for rule in rules:
            if rule["field"] == "score":
                continue
            clause = _sql_clause_for_rule(rule, user)
            if clause is not None:
                clauses.append(clause)
        if clauses:
            stmt = stmt.where(or_(*clauses) if match_mode == "any" else and_(*clauses))

    return stmt


def _apply_sort(stmt, sort_by: str, descending: bool):
    order_fn = desc if descending else asc
    col_map = {
        "scraped_at": Result.scraped_at,
        "name": Result.name,
        "category": Result.category,
        "city": Result.city,
        "state": Result.state,
        "rating": Result.rating,
        "reviews_count": Result.reviews_count,
        "status": Result.status,
    }
    if sort_by == "job_name":
        return stmt.join(Job, Job.id == Result.job_id).order_by(
            order_fn(Job.name).nulls_last(), Result.scraped_at.desc()
        )
    col = col_map.get(sort_by, Result.scraped_at)
    return stmt.order_by(order_fn(col).nulls_last(), Result.id)


def _enrich_result_rows(
    db: Session,
    user: User,
    rows: list[Result],
    score_weights: dict[str, int],
) -> list[dict]:
    if not rows:
        return []

    job_ids = list({r.job_id for r in rows})
    job_rows = db.execute(
        select(Job.id, Job.name, Job.source).where(Job.id.in_(job_ids))
    ).all()
    jobs_by_id = {jid: (jname, jsource) for jid, jname, jsource in job_rows}

    result_ids = [r.id for r in rows]
    membership_rows = db.execute(
        select(LeadSetMember.result_id, LeadSet.id, LeadSet.name, LeadSet.color)
        .join(LeadSet, LeadSet.id == LeadSetMember.lead_set_id)
        .where(LeadSet.owner_id == user.id, LeadSetMember.result_id.in_(result_ids))
        .order_by(LeadSet.name)
    ).all()
    sets_by_result: dict[uuid.UUID, list[dict]] = defaultdict(list)
    for rid, sid, sname, scolor in membership_rows:
        sets_by_result[rid].append({"id": str(sid), "name": sname, "color": scolor})

    out: list[dict] = []
    for r in rows:
        base = _result_dict(r)
        jname, jsource = jobs_by_id.get(r.job_id, (None, None))
        base["jobName"] = jname
        base["jobSource"] = jsource
        base["score"] = lead_score(r, score_weights)
        base["sets"] = sets_by_result.get(r.id, [])
        base["dedupeKey"] = compute_dedupe_key(r)
        out.append(base)
    return out


def _lead_set_dict(lead_set: LeadSet, count: int) -> dict:
    return {
        "id": str(lead_set.id),
        "name": lead_set.name,
        "description": lead_set.description,
        "color": lead_set.color,
        "leadsCount": count,
        "createdAt": lead_set.created_at.isoformat(),
        "updatedAt": lead_set.updated_at.isoformat(),
    }


def _safe_unlink(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
