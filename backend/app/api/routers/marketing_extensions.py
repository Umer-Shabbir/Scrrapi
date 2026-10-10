"""Extension endpoints mounted under /api/marketing:

- GET/PUT /messaging-keys                -> masked WA, Social DM, Airtable, Sheets creds
- GET/POST /webhooks/whatsapp/meta       -> public Meta WhatsApp Cloud API webhook
- POST /webhooks/whatsapp/twilio         -> public Twilio WhatsApp inbound webhook
- GET/POST/PATCH/DELETE /tasks           -> Social DM / Manual Follow-Up Task queue
- POST /tasks/bulk                       -> bulk mark done/skipped/open
- POST /automations/{id}/trigger-schedule -> force-run schedule_trigger nodes immediately
"""

from __future__ import annotations

import hmac
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_app_db, get_current_user, require_owner
from app.db.models.marketing import (
    ENROLLMENT_RUNNING_STATUSES,
    TASK_PLATFORMS,
    TASK_STATUSES,
    Automation,
    AutomationEnrollment,
    AutomationMessage,
    AutomationStepLog,
    FollowUpTask,
)
from app.db.models.result import Result
from app.db.models.user import User
from app.marketing.engine import sync_schedule_triggers
from app.marketing.messaging_keys import (
    MESSAGING_KEY_SPECS,
    get_messaging_key,
    get_messaging_key_status,
    set_messaging_key,
)
from app.marketing.time_utils import utc_now
from app.marketing.whatsapp import (
    is_opt_out_text,
    normalize_phone_digits,
    parse_meta_webhook_events,
    parse_twilio_webhook_event,
    verify_meta_signature,
    verify_twilio_signature,
)

router = APIRouter()


# ------------------------------------------------------------ messaging / sheets keys


class MessagingKeysUpdateRequest(BaseModel):
    metaWhatsappAccessToken: str | None = None
    metaWhatsappPhoneNumberId: str | None = None
    metaWhatsappVerifyToken: str | None = None
    metaWhatsappAppSecret: str | None = None
    twilioAccountSid: str | None = None
    twilioAuthToken: str | None = None
    twilioWhatsappFrom: str | None = None
    unipileApiKey: str | None = None
    unipileDsn: str | None = None
    unipileAccountId: str | None = None
    heyreachApiKey: str | None = None
    heyreachCampaignId: str | None = None
    airtableApiKey: str | None = None
    googleSheetsCredentialsJson: str | None = None


@router.get("/messaging-keys")
def get_marketing_messaging_keys(
    _user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    return get_messaging_key_status(db)


@router.put("/messaging-keys")
def update_marketing_messaging_keys(
    payload: MessagingKeysUpdateRequest,
    _user: User = Depends(require_owner),
    db: Session = Depends(get_app_db),
) -> dict:
    fields_set = payload.model_fields_set
    valid_fields = {spec[0] for spec in MESSAGING_KEY_SPECS}
    for field in fields_set:
        if field in valid_fields:
            set_messaging_key(db, field, getattr(payload, field))
    return get_messaging_key_status(db)


# -------------------------------------------------------- inbound WhatsApp webhooks


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _record_inbound_whatsapp(db: Session, event: dict[str, Any]) -> bool:
    """Match an inbound WhatsApp message to its outbound enrollment and persist it.

    Scoped by provider and configured webhook-owning phone number / phone_number_id
    so a cross-tenant or spoofed STOP cannot suppress another owner's leads.
    """
    from_digits = normalize_phone_digits(event.get("from_phone"))
    if not from_digits:
        return False
    tail = from_digits[-9:] if len(from_digits) >= 9 else from_digits
    provider = str(event.get("provider") or "").strip().lower() or None

    # Scope by configured business phone number / phone_number_id when present (fail closed).
    to_raw = str(event.get("to_phone") or "").strip()
    if provider == "meta":
        configured_id = (get_messaging_key(db, "metaWhatsappPhoneNumberId") or "").strip()
        meta_phone_id = str(event.get("phone_number_id") or "").strip()
        if configured_id and meta_phone_id != configured_id:
            return False
    elif provider == "twilio":
        configured_from = normalize_phone_digits(get_messaging_key(db, "twilioWhatsappFrom"))
        to_digits = normalize_phone_digits(to_raw)
        if configured_from and to_digits != configured_from:
            return False

    base_stmt = (
        select(AutomationMessage, AutomationEnrollment, Automation, Result)
        .join(AutomationEnrollment, AutomationEnrollment.id == AutomationMessage.enrollment_id)
        .join(Automation, Automation.id == AutomationMessage.automation_id)
        .join(Result, Result.id == AutomationEnrollment.result_id)
        .where(
            AutomationMessage.channel == "whatsapp",
            AutomationMessage.direction == "outbound",
            AutomationMessage.recipient_phone.ilike(f"%{_escape_like(tail)}", escape="\\"),
        )
    )
    if provider:
        base_stmt = base_stmt.where(AutomationMessage.provider == provider)

    # Prefer exact context/in_reply_to match when provided by Meta webhook.
    in_reply_to = event.get("in_reply_to")
    outbound = None
    if in_reply_to:
        outbound = db.execute(
            base_stmt.where(AutomationMessage.provider_message_id == in_reply_to)
            .order_by(desc(AutomationMessage.sent_at))
            .limit(1)
        ).first()
    if outbound is None:
        outbound = db.execute(
            base_stmt.order_by(desc(AutomationMessage.sent_at)).limit(1)
        ).first()

    if outbound is None:
        return False

    out_msg, enr, auto, res = outbound
    now = utc_now()
    body = str(event.get("body") or "")
    opt_out = is_opt_out_text(body)

    # Dedupe repeated webhook deliveries by provider_message_id
    prov_mid = event.get("provider_message_id")
    if prov_mid:
        exists = db.scalar(
            select(AutomationMessage.id).where(
                AutomationMessage.provider_message_id == prov_mid,
                AutomationMessage.direction == "inbound",
            )
        )
        if exists:
            return True

    db.add(
        AutomationMessage(
            automation_id=auto.id,
            enrollment_id=enr.id,
            node_id=out_msg.node_id,
            email_account_id=None,
            direction="inbound",
            channel="whatsapp",
            provider=event.get("provider") or out_msg.provider,
            recipient_email=enr.recipient_email,
            recipient_phone=event.get("from_phone"),
            sender_email=event.get("from_phone"),
            subject="WhatsApp Reply" + (" (STOP Opt-Out)" if opt_out else ""),
            body_text=body[:4000],
            in_reply_to=event.get("in_reply_to") or out_msg.provider_message_id,
            provider_message_id=prov_mid,
            status="replied",
            sent_at=now,
        )
    )

    enr.replied_at = now
    enr.updated_at = now
    if opt_out:
        res.suppressed = True
        if enr.status in ENROLLMENT_RUNNING_STATUSES:
            enr.status = "suppressed"
            enr.completed_at = now
        db.add(
            AutomationStepLog(
                automation_id=auto.id,
                enrollment_id=enr.id,
                node_id=out_msg.node_id,
                node_type="send_whatsapp",
                outcome="suppressed",
                summary=f"WhatsApp STOP opt-out received from {event.get('from_phone')}",
                details_json={"body": body[:200]},
                created_at=now,
            )
        )
    elif auto.stop_on_reply and enr.status in ENROLLMENT_RUNNING_STATUSES:
        enr.status = "replied"
        enr.completed_at = now
        db.add(
            AutomationStepLog(
                automation_id=auto.id,
                enrollment_id=enr.id,
                node_id=out_msg.node_id,
                node_type="send_whatsapp",
                outcome="replied",
                summary=f"WhatsApp reply received from {event.get('from_phone')}",
                details_json={"body": body[:200]},
                created_at=now,
            )
        )
    db.commit()
    return True


@router.get("/webhooks/whatsapp/meta")
def verify_meta_whatsapp_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
    db: Session = Depends(get_app_db),
) -> Response:
    expected = get_messaging_key(db, "metaWhatsappVerifyToken")
    if (
        hub_mode == "subscribe"
        and expected
        and hub_verify_token is not None
        and hmac.compare_digest(hub_verify_token, expected)
    ):
        return PlainTextResponse(content=hub_challenge or "", status_code=200)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="verification failed")


@router.post("/webhooks/whatsapp/meta")
async def receive_meta_whatsapp_webhook(
    request: Request,
    db: Session = Depends(get_app_db),
) -> dict:
    raw = await request.body()
    app_secret = get_messaging_key(db, "metaWhatsappAppSecret")
    if not app_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Meta WhatsApp webhook signing secret is not configured",
        )
    sig = request.headers.get("X-Hub-Signature-256")
    if not verify_meta_signature(raw, sig, app_secret):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid signature")
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="invalid JSON payload"
        ) from exc
    events = parse_meta_webhook_events(payload if isinstance(payload, dict) else {})
    matched = sum(1 for ev in events if _record_inbound_whatsapp(db, ev))
    return {"ok": True, "received": len(events), "matched": matched}


@router.post("/webhooks/whatsapp/twilio")
async def receive_twilio_whatsapp_webhook(
    request: Request,
    db: Session = Depends(get_app_db),
) -> Response:
    auth_token = get_messaging_key(db, "twilioAuthToken")
    if not auth_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Twilio auth token is not configured",
        )
    form_data = await request.form()
    form = {k: str(v) for k, v in form_data.items()}
    sig = request.headers.get("X-Twilio-Signature")
    if not verify_twilio_signature(str(request.url), form, sig, auth_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid signature")
    ev = parse_twilio_webhook_event(form)
    if ev:
        _record_inbound_whatsapp(db, ev)
    return Response(content="<Response></Response>", media_type="application/xml")


# ----------------------------------------------------------- manual schedule trigger


class TriggerScheduleRequest(BaseModel):
    node_id: str | None = Field(default=None, alias="nodeId")


@router.post("/automations/{automation_id}/trigger-schedule")
def trigger_automation_schedule_now(
    automation_id: str,
    payload: TriggerScheduleRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    try:
        aid = uuid.UUID(automation_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="automation not found") from exc
    auto = db.execute(
        select(Automation).where(Automation.id == aid, Automation.owner_id == user.id)
    ).scalar_one_or_none()
    if auto is None:
        raise HTTPException(status_code=404, detail="automation not found")
    target_node_id = (payload.node_id or "").strip() or None if payload else None
    if target_node_id:
        from app.marketing.graph import index_graph

        nodes_by_id, _ = index_graph(auto.graph_json or {})
        node = nodes_by_id.get(target_node_id)
        if not node or node.get("type") != "schedule_trigger":
            raise HTTPException(status_code=404, detail="schedule_trigger node not found")
    enrolled = sync_schedule_triggers(db, auto, force=True, node_id=target_node_id)
    if enrolled > 0 and auto.status == "active":
        try:
            from app.workers.tasks import run_automation_tick

            run_automation_tick.delay(str(auto.id))
        except Exception:  # noqa: BLE001 -- keep API responsive if broker is offline
            pass
    return {"ok": True, "enrolled": enrolled}


# ---------------------------------------------------- social DM / follow-up tasks API


class CreateTaskRequest(BaseModel):
    result_id: str | None = Field(default=None, alias="resultId")
    automation_id: str | None = Field(default=None, alias="automationId")
    platform: str = "linkedin"
    target_url: str | None = Field(default=None, max_length=500, alias="targetUrl")
    title: str = Field(min_length=1, max_length=255)
    message_text: str = Field(default="", alias="messageText")
    notes: str | None = None
    assigned_to_user_id: str | None = Field(default=None, alias="assignedToUserId")
    due_at: str | None = Field(default=None, alias="dueAt")


class UpdateTaskRequest(BaseModel):
    status: str | None = None
    message_text: str | None = Field(default=None, alias="messageText")
    notes: str | None = None
    target_url: str | None = Field(default=None, max_length=500, alias="targetUrl")
    title: str | None = Field(default=None, max_length=255)
    assigned_to_user_id: str | None = Field(default=None, alias="assignedToUserId")
    due_at: str | None = Field(default=None, alias="dueAt")


class BulkTaskRequest(BaseModel):
    task_ids: list[str] = Field(min_length=1, alias="taskIds")
    status: str


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def _task_dict(
    task: FollowUpTask,
    res: Result | None = None,
    auto: Automation | None = None,
    assignee: User | None = None,
) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "automationId": str(task.automation_id) if task.automation_id else None,
        "automationName": auto.name if auto else None,
        "enrollmentId": str(task.enrollment_id) if task.enrollment_id else None,
        "resultId": str(task.result_id) if task.result_id else None,
        "leadName": res.name if res else None,
        "leadCity": res.city if res else None,
        "leadPhone": (res.mobile_phone or res.phone) if res else None,
        "leadEmail": res.email if res else None,
        "nodeId": task.node_id,
        "assignedToUserId": str(task.assigned_to_user_id) if task.assigned_to_user_id else None,
        "assignedToEmail": assignee.email if assignee else None,
        "platform": task.platform,
        "targetUrl": task.target_url,
        "title": task.title,
        "messageText": task.message_text,
        "notes": task.notes,
        "status": task.status,
        "apiProvider": task.api_provider,
        "apiStatus": task.api_status,
        "apiError": task.api_error,
        "dueAt": task.due_at.isoformat() if task.due_at else None,
        "completedAt": task.completed_at.isoformat() if task.completed_at else None,
        "createdAt": task.created_at.isoformat(),
        "updatedAt": task.updated_at.isoformat(),
    }


@router.get("/tasks")
def list_follow_up_tasks(
    status_filter: str | None = Query(default=None, alias="status"),
    platform: str | None = Query(default=None),
    automation_id: str | None = Query(default=None, alias="automationId"),
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200, alias="pageSize"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    stmt = (
        select(FollowUpTask, Result, Automation, User)
        .outerjoin(Result, Result.id == FollowUpTask.result_id)
        .outerjoin(Automation, Automation.id == FollowUpTask.automation_id)
        .outerjoin(User, User.id == FollowUpTask.assigned_to_user_id)
        .where(FollowUpTask.owner_id == user.id)
    )
    if status_filter and status_filter in TASK_STATUSES:
        stmt = stmt.where(FollowUpTask.status == status_filter)
    if platform and platform in TASK_PLATFORMS:
        stmt = stmt.where(FollowUpTask.platform == platform)
    if automation_id:
        try:
            stmt = stmt.where(FollowUpTask.automation_id == uuid.UUID(automation_id))
        except ValueError:
            return {"items": [], "total": 0, "openCount": 0}

    ql = (q or "").strip()
    if ql:
        pattern = f"%{_escape_like(ql)}%"
        stmt = stmt.where(
            or_(
                FollowUpTask.title.ilike(pattern, escape="\\"),
                FollowUpTask.message_text.ilike(pattern, escape="\\"),
                FollowUpTask.notes.ilike(pattern, escape="\\"),
                Result.name.ilike(pattern, escape="\\"),
                Automation.name.ilike(pattern, escape="\\"),
            )
        )

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    open_count = (
        db.scalar(
            select(func.count())
            .select_from(FollowUpTask)
            .where(FollowUpTask.owner_id == user.id, FollowUpTask.status == "open")
        )
        or 0
    )
    page_rows = db.execute(
        stmt.order_by(desc(FollowUpTask.created_at))
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "page": page,
        "pageSize": page_size,
        "openCount": open_count,
        "items": [_task_dict(t, r, a, u) for t, r, a, u in page_rows],
    }


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
def create_follow_up_task(
    payload: CreateTaskRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    plat = payload.platform.strip().lower()
    if plat not in TASK_PLATFORMS:
        plat = "other"
    now = utc_now()
    rid = uuid.UUID(payload.result_id) if payload.result_id else None
    aid = uuid.UUID(payload.automation_id) if payload.automation_id else None
    uid = uuid.UUID(payload.assigned_to_user_id) if payload.assigned_to_user_id else None

    task = FollowUpTask(
        owner_id=user.id,
        result_id=rid,
        automation_id=aid,
        assigned_to_user_id=uid,
        platform=plat,
        target_url=payload.target_url,
        title=payload.title.strip(),
        message_text=payload.message_text,
        notes=payload.notes,
        status="open",
        api_status="manual",
        due_at=_parse_iso(payload.due_at),
        created_at=now,
        updated_at=now,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return _task_dict(task)


@router.patch("/tasks/{task_id}")
def update_follow_up_task(
    task_id: str,
    payload: UpdateTaskRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    try:
        tid = uuid.UUID(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="task not found") from exc
    task = db.execute(
        select(FollowUpTask).where(FollowUpTask.id == tid, FollowUpTask.owner_id == user.id)
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")

    now = utc_now()
    fields_set = payload.model_fields_set
    if "status" in fields_set and payload.status is not None:
        if payload.status not in TASK_STATUSES:
            raise HTTPException(status_code=422, detail="invalid task status")
        task.status = payload.status
        if payload.status in {"done", "skipped"}:
            task.completed_at = now
            task.completed_by_user_id = user.id
        else:
            task.completed_at = None
            task.completed_by_user_id = None
    if "message_text" in fields_set and payload.message_text is not None:
        task.message_text = payload.message_text
    if "notes" in fields_set:
        task.notes = payload.notes
    if "target_url" in fields_set:
        task.target_url = payload.target_url
    if "title" in fields_set and payload.title:
        task.title = payload.title.strip()
    if "assigned_to_user_id" in fields_set:
        if payload.assigned_to_user_id:
            try:
                task.assigned_to_user_id = uuid.UUID(payload.assigned_to_user_id)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="invalid assignee id") from exc
        else:
            task.assigned_to_user_id = None
    if "due_at" in fields_set:
        task.due_at = _parse_iso(payload.due_at)

    task.updated_at = now
    db.commit()
    db.refresh(task)
    return _task_dict(task)


@router.post("/tasks/bulk")
def bulk_update_follow_up_tasks(
    payload: BulkTaskRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    if payload.status not in TASK_STATUSES:
        raise HTTPException(status_code=422, detail="invalid task status")
    tids: list[uuid.UUID] = []
    for raw in payload.task_ids:
        try:
            tids.append(uuid.UUID(raw))
        except ValueError:
            continue
    if not tids:
        return {"updated": 0}
    now = utc_now()
    rows = (
        db.execute(
            select(FollowUpTask).where(
                FollowUpTask.owner_id == user.id, FollowUpTask.id.in_(tids)
            )
        )
        .scalars()
        .all()
    )
    for task in rows:
        task.status = payload.status
        task.updated_at = now
        if payload.status in {"done", "skipped"}:
            task.completed_at = now
            task.completed_by_user_id = user.id
        else:
            task.completed_at = None
            task.completed_by_user_id = None
    db.commit()
    return {"updated": len(rows)}


@router.delete("/tasks/{task_id}")
def delete_follow_up_task(
    task_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_app_db),
) -> dict:
    try:
        tid = uuid.UUID(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="task not found") from exc
    task = db.execute(
        select(FollowUpTask).where(FollowUpTask.id == tid, FollowUpTask.owner_id == user.id)
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    db.delete(task)
    db.commit()
    return {"ok": True}
