from __future__ import annotations

from datetime import date, datetime, time, timedelta
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.endpoints.hr_workspace import require_hr_or_admin
from app.core import get_db
from app.services.schedule_period import exact_assignment_end
from app.models.attendance_schedule import AttendanceSchedule, AttendanceScheduleAssignment, AttendanceScheduleItem, AttendanceScheduleOverride
from app.models.employees import Employees
from app.models.fields import Field as FieldModel
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.sector import Sector
from app.models.zone import Zone
from app.models.route import Route
from app.models.shift import Shift
from app.models.site_location import SiteLocation
from app.models.audit_logs import AuditLog


router = APIRouter(prefix="/attendance-schedules", tags=["attendance_schedules"])


class ScheduleItemInput(BaseModel):
    match_type: Literal["DATE", "WEEKDAY", "CYCLE_DAY"] = "WEEKDAY"
    specific_date: date | None = None
    cycle_week: int | None = Field(default=None, gt=0)
    weekday: int | None = Field(default=None, ge=1, le=7)
    day_type: Literal["WORK", "OFF", "HOLIDAY"]
    shift_id: int | None = Field(default=None, gt=0)
    work_mode: Literal["ONSITE", "WFH"] | None = None
    planned_start_time: time | None = None
    planned_end_time: time | None = None
    reason: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def valid_item(self) -> "ScheduleItemInput":
        if self.match_type == "DATE" and (self.specific_date is None or self.weekday is not None or self.cycle_week is not None):
            raise ValueError("A DATE item needs only specific_date")
        if self.match_type == "WEEKDAY" and (self.weekday is None or self.specific_date is not None or self.cycle_week is not None):
            raise ValueError("A WEEKDAY item needs only weekday")
        if self.match_type == "CYCLE_DAY" and (self.weekday is None or self.cycle_week is None or self.specific_date is not None):
            raise ValueError("A CYCLE_DAY item needs cycle_week and weekday")
        if self.day_type == "WORK":
            if self.shift_id is None or self.work_mode is None:
                raise ValueError("A workday needs a shift and work mode")
        elif any(value is not None for value in (self.shift_id, self.work_mode, self.planned_start_time, self.planned_end_time)):
            raise ValueError("A day off or holiday cannot have a shift")
        return self


class ScheduleInput(BaseModel):
    schedule_code: str = Field(min_length=1, max_length=30)
    schedule_name: str = Field(min_length=1, max_length=100)
    period_type: Literal["DAY", "WEEK", "MONTH", "YEAR"] = "WEEK"
    period_count: int = Field(default=1, gt=0, le=100)
    design_type: Literal["FIXED", "CUSTOM"] = "FIXED"
    period_start: date | None = None
    period_end: date | None = None
    repeat_enabled: bool = True
    repeat_type: Literal["DAILY", "WEEKLY", "MONTHLY", "YEARLY"] | None = "WEEKLY"
    repeat_interval: int = Field(default=1, gt=0, le=100)
    lifecycle_status: Literal["DRAFT", "PENDING_APPROVAL", "APPROVED", "PUBLISHED"] = "PUBLISHED"
    items: list[ScheduleItemInput] = Field(min_length=1, max_length=366)

    @model_validator(mode="after")
    def valid_schedule(self) -> "ScheduleInput":
        if self.period_end is not None and (self.period_start is None or self.period_end < self.period_start):
            raise ValueError("A schedule period end needs an earlier period start")
        if not self.repeat_enabled and self.period_start is None:
            raise ValueError("A non-repeating schedule needs period_start")
        keys = [(item.match_type, item.specific_date, item.cycle_week, item.weekday) for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("Each schedule item selector can appear only once")
        for item in self.items:
            if item.match_type != "CYCLE_DAY":
                continue
            if self.period_type == "WEEK" and (item.cycle_week or 0) <= self.period_count:
                continue
            if self.period_type == "MONTH" and (item.cycle_week or 0) <= 5:
                continue
            raise ValueError("Cycle day must fit a weekly cycle or the 1st–5th weekday of a month")
        return self


class ScheduleDesignUpdate(ScheduleInput):
    is_active: bool
    reason: str = Field(min_length=8, max_length=500)
    expected_updated_at: datetime | None = None

    @model_validator(mode="after")
    def valid_update(self):
        if not self.schedule_code.strip() or not self.schedule_name.strip() or len(self.reason.strip()) < 8:
            raise ValueError("Code, name and a change reason are required")
        return self


class ScheduleAssignmentInput(BaseModel):
    target_scope: Literal["FIELD", "DEPARTMENT", "DIVISION", "SECTOR", "ZONE", "ROUTE", "EMPLOYEE"]
    target_id: str = Field(min_length=1, max_length=20)
    schedule_id: int = Field(gt=0)
    effective_from: date
    effective_to: date | None = None
    checkin_location_type: Literal["REGISTERED", "UNREGISTERED"] = "REGISTERED"
    checkin_location_id: int | None = Field(default=None, gt=0)
    checkout_location_type: Literal["REGISTERED", "UNREGISTERED"] = "REGISTERED"
    checkout_location_id: int | None = Field(default=None, gt=0)
    reason: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def valid_assignment(self) -> "ScheduleAssignmentInput":
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("End date must be on or after start date")
        if self.checkin_location_type == "UNREGISTERED" and self.checkin_location_id is not None:
            raise ValueError("Unregistered check-in cannot have a site ID")
        if self.checkout_location_type == "UNREGISTERED" and self.checkout_location_id is not None:
            raise ValueError("Unregistered check-out cannot have a site ID")
        return self


class ScheduleOverrideInput(BaseModel):
    schedule_assign_id: int = Field(gt=0)
    work_date: date
    day_type: Literal["WORK", "OFF", "HOLIDAY"]
    shift_id: int | None = Field(default=None, gt=0)
    work_mode: Literal["ONSITE", "WFH"] | None = None
    planned_start_time: time | None = None
    planned_end_time: time | None = None
    priority: int = 0
    reason: str = Field(min_length=8, max_length=255)

    @model_validator(mode="after")
    def valid_override(self) -> "ScheduleOverrideInput":
        if self.day_type == "WORK" and (self.shift_id is None or self.work_mode is None):
            raise ValueError("A work override needs a shift and work mode")
        if self.day_type != "WORK" and any(value is not None for value in (
            self.shift_id, self.work_mode, self.planned_start_time, self.planned_end_time,
        )):
            raise ValueError("An off-day override cannot have work settings")
        return self


class OverrideApprovalInput(BaseModel):
    approval_status: Literal["APPROVED", "REJECTED", "CANCELLED"]


class ScheduleOverrideUpdate(ScheduleOverrideInput):
    approval_status: Literal["DRAFT", "PENDING_APPROVAL", "APPROVED", "REJECTED", "CANCELLED"]


def _override_assignment(db: Session, payload: ScheduleOverrideInput) -> AttendanceScheduleAssignment:
    assignment = db.get(AttendanceScheduleAssignment, payload.schedule_assign_id)
    if assignment is None or not assignment.is_active:
        raise HTTPException(status_code=400, detail="Active schedule assignment not found")
    if db.get(AttendanceSchedule, assignment.schedule_id).operational: raise HTTPException(409, "Use the operational schedule editor")
    if payload.work_date < assignment.effective_from or (
        assignment.effective_to is not None and payload.work_date > assignment.effective_to
    ):
        raise HTTPException(status_code=400, detail="Override date is outside the assignment period")
    if payload.shift_id is not None and db.get(Shift, payload.shift_id) is None:
        raise HTTPException(status_code=400, detail="Shift does not exist")
    return assignment


def _override_snapshot(row: AttendanceScheduleOverride) -> dict:
    return {key: str(getattr(row, key)) if getattr(row, key) is not None else None for key in (
        "schedule_assign_id", "work_date", "target_scope", "target_id", "day_type", "shift_id",
        "work_mode", "planned_start_time", "planned_end_time", "priority", "reason",
        "approval_status", "is_active", "approved_by", "approved_at",
    )}


def _audit_override(db: Session, actor: Employees, request: Request, event: str, override_id: int, before: dict, after: dict) -> None:
    db.add(AuditLog(
        employee_code=actor.employee_code, user_name=actor.employee_code,
        ip_address=request.client.host if request.client else "unknown",
        action=json.dumps({"type": event, "override_id": override_id, "before": before, "after": after}, ensure_ascii=False),
    ))


def create_schedule(
    payload: ScheduleInput,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    for item in payload.items:
        if item.shift_id is not None and db.get(Shift, item.shift_id) is None:
            raise HTTPException(status_code=400, detail=f"Shift {item.shift_id} does not exist")
    schedule = AttendanceSchedule(
        schedule_code=payload.schedule_code,
        schedule_name=payload.schedule_name,
        period_type=payload.period_type,
        period_count=payload.period_count,
        design_type=payload.design_type,
        period_start=payload.period_start,
        period_end=payload.period_end,
        repeat_enabled=payload.repeat_enabled,
        repeat_type=payload.repeat_type,
        repeat_interval=payload.repeat_interval,
        lifecycle_status=payload.lifecycle_status,
        created_by=admin.employee_code,
    )
    try:
        db.add(schedule)
        db.flush()
        for sequence_no, item in enumerate(payload.items, start=1):
            db.add(AttendanceScheduleItem(schedule_id=schedule.schedule_id, sequence_no=sequence_no, **item.model_dump()))
        db.commit()
        return {"schedule_id": schedule.schedule_id, "schedule_code": schedule.schedule_code, "items": len(payload.items)}
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid or duplicate schedule") from error


DESIGN_FIELDS = ("schedule_code", "schedule_name", "period_type", "period_count", "design_type", "period_start", "period_end", "repeat_enabled", "repeat_type", "repeat_interval")
ITEM_FIELDS = tuple(ScheduleItemInput.model_fields)


def _selector(item):
    return (item.match_type, item.specific_date, item.cycle_week, item.weekday)


def _item_values(item):
    return {field: getattr(item, field) for field in ITEM_FIELDS}


def save_schedule_design(db: Session, actor: Employees, request: Request, schedule: AttendanceSchedule,
                         payload: ScheduleDesignUpdate, *, team: bool = False) -> dict:
    if schedule.operational: raise HTTPException(409, "Use the operational schedule editor")
    from app.api.endpoints.hr_governance import _audit, _check
    if payload.expected_updated_at is not None and schedule.updated_at != payload.expected_updated_at:
        raise HTTPException(409, "Schedule changed; reopen it before saving")
    values = {key: getattr(payload, key) for key in DESIGN_FIELDS}
    values.update(schedule_code=payload.schedule_code.strip(), schedule_name=payload.schedule_name.strip())
    before = {key: getattr(schedule, key) for key in DESIGN_FIELDS}
    # Existing item edits use HR role access. Parent identity, design and status
    # changes require the existing global governance action (or team ownership).
    if not team and (values != before or payload.is_active != schedule.is_active):
        if not actor.is_active:
            raise HTTPException(403, "Inactive account")
        _check(db, actor, "attendance.schedule_manage", "attendance", "schedule_manage")
    assignments = list(db.scalars(select(AttendanceScheduleAssignment).where(
        AttendanceScheduleAssignment.schedule_id == schedule.schedule_id,
        AttendanceScheduleAssignment.is_active.is_(True))))
    if schedule.is_active and not payload.is_active and any(a.effective_from <= date.today() and (a.effective_to is None or a.effective_to >= date.today()) for a in assignments):
        raise HTTPException(409, "Active assignments reference this schedule; end them first")
    existing = list(db.scalars(select(AttendanceScheduleItem).where(AttendanceScheduleItem.schedule_id == schedule.schedule_id)))
    current = {_selector(i): i for i in existing if i.is_current}
    incoming = {_selector(i): i for i in payload.items}
    for key, item in incoming.items():
        if item.shift_id is not None:
            shift = db.get(Shift, item.shift_id)
            if shift is None:
                raise HTTPException(400, f"Shift {item.shift_id} does not exist")
            if not shift.is_active and (key not in current or current[key].shift_id != item.shift_id):
                raise HTTPException(400, "Choose an active shift for newly configured working days")
        if item.specific_date and ((payload.period_start and item.specific_date < payload.period_start) or (payload.period_end and item.specific_date > payload.period_end)):
            raise HTTPException(400, "A pattern date is outside the schedule period")
    # Never move an active assignment outside a newly configured date window.
    # Old sparse schedules can still be edited; check only new coverage loss.
    date_fields = ("period_type", "period_count", "design_type", "period_start", "period_end", "repeat_enabled", "repeat_type", "repeat_interval")
    calendar_changed = any(values[k] != before[k] for k in date_fields)
    removed = set(current) - set(incoming)
    if assignments and (calendar_changed or removed):
        dates = {i.specific_date for i in incoming.values() if i.match_type == "DATE"}
        weekdays = {i.weekday for i in incoming.values() if i.match_type == "WEEKDAY"}
        cycle_days = {i.weekday for i in incoming.values() if i.match_type == "CYCLE_DAY"}
        for a in assignments:
            if dates:
                try:
                    if a.effective_to is None:
                        raise ValueError("Existing open-ended assignment cannot use a finite pattern")
                    exact_assignment_end(payload, a.effective_from, a.effective_to, dates)
                except ValueError as exc:
                    raise HTTPException(409, str(exc)) from exc
            else:
                if payload.period_start and a.effective_from < payload.period_start or payload.period_end and (a.effective_to is None or a.effective_to > payload.period_end):
                    raise HTTPException(409, "Existing assignment is outside the proposed schedule window")
                span = 7 if a.effective_to is None else min(7, (a.effective_to-a.effective_from).days+1)
                required = {(a.effective_from+timedelta(days=n)).isoweekday() for n in range(span)}
                if not required.issubset(weekdays or cycle_days):
                    raise HTTPException(409, "Proposed schedule no longer covers an existing assignment")
    before.update(is_active=bool(schedule.is_active), items=[_item_values(i) for i in current.values()])
    now = datetime.now()
    try:
        for k, old in current.items():
            if k not in incoming or _item_values(old) != _item_values(incoming[k]):
                old.is_current = False
                old.lifecycle_status = "RETIRED"
                old.updated_at = now
        db.flush()  # Release current-selector uniqueness before adding a replacement.
        sequence = max((i.sequence_no for i in existing), default=0)
        for k, item in incoming.items():
            old = current.get(k)
            if old is not None and _item_values(old) == _item_values(item):
                continue
            sequence += 1
            db.add(AttendanceScheduleItem(schedule_id=schedule.schedule_id, sequence_no=sequence,
                   item_version=old.item_version+1 if old else 1,
                   supersedes_item_id=old.schedule_item_id if old else None,
                   **item.model_dump()))
        for k, value in values.items():
            setattr(schedule, k, value)
        schedule.is_active = payload.is_active
        schedule.updated_at = now
        schedule.updated_by = actor.employee_code
        _audit(db, actor, request, "TEAM_SCHEDULE_CHANGED" if team else "HR_SCHEDULE_CHANGED", str(schedule.schedule_id), before,
               {**values, "is_active": payload.is_active, "items": [i.model_dump() for i in payload.items]}, payload.reason.strip())
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Invalid or duplicate schedule design") from exc
    return {"id": schedule.schedule_id, "items": len(incoming)}


def update_schedule_design(schedule_id: int, payload: ScheduleDesignUpdate, request: Request,
                           db: Session = Depends(get_db), admin: Employees = Depends(require_hr_or_admin)) -> dict:
    schedule = db.get(AttendanceSchedule, schedule_id)
    if schedule is None:
        raise HTTPException(404, "Schedule not found")
    return save_schedule_design(db, admin, request, schedule, payload)


def update_schedule_item(
    schedule_item_id: int,
    payload: ScheduleItemInput,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    item = db.get(AttendanceScheduleItem, schedule_item_id)
    if item is None or not item.is_current:
        raise HTTPException(status_code=404, detail="Current schedule item not found")
    schedule = db.get(AttendanceSchedule, item.schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    if schedule.operational: raise HTTPException(409, "Use the operational schedule editor")
    if payload.match_type == "CYCLE_DAY" and not (
        (schedule.period_type == "WEEK" and payload.cycle_week <= schedule.period_count)
        or (schedule.period_type == "MONTH" and payload.cycle_week <= 5)
    ):
        raise HTTPException(status_code=400, detail="Cycle day exceeds the schedule")
    if payload.shift_id is not None and db.get(Shift, payload.shift_id) is None:
        raise HTTPException(status_code=400, detail="Shift does not exist")
    for field, value in payload.model_dump().items():
        setattr(item, field, value)
    item.updated_at = datetime.now()
    try:
        db.commit()
        return {"schedule_item_id": item.schedule_item_id, "updated_by": admin.employee_code}
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid or duplicate schedule item") from error


def add_schedule_item(
    schedule_id: int,
    payload: ScheduleItemInput,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    schedule = db.get(AttendanceSchedule, schedule_id)
    if schedule is None or not schedule.is_active:
        raise HTTPException(status_code=404, detail="Active schedule not found")
    if schedule.operational: raise HTTPException(409, "Use the operational schedule editor")
    if payload.match_type == "CYCLE_DAY" and not (
        (schedule.period_type == "WEEK" and payload.cycle_week <= schedule.period_count)
        or (schedule.period_type == "MONTH" and payload.cycle_week <= 5)
    ):
        raise HTTPException(status_code=400, detail="Cycle week exceeds the schedule")
    if payload.match_type == "DATE" and (
        (schedule.period_start and payload.specific_date < schedule.period_start) or
        (schedule.period_end and payload.specific_date > schedule.period_end)
    ):
        raise HTTPException(status_code=400, detail="Date is outside the schedule period")
    if payload.shift_id is not None and db.get(Shift, payload.shift_id) is None:
        raise HTTPException(status_code=400, detail="Shift does not exist")
    next_sequence = max(db.scalars(select(AttendanceScheduleItem.sequence_no).where(
        AttendanceScheduleItem.schedule_id == schedule_id,
    )).all(), default=0) + 1
    item = AttendanceScheduleItem(schedule_id=schedule_id, sequence_no=next_sequence, **payload.model_dump())
    db.add(item)
    schedule.updated_by = admin.employee_code
    schedule.updated_at = datetime.now()
    try:
        db.commit()
        return {"schedule_item_id": item.schedule_item_id}
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Schedule already has an item for that date or weekday") from error


def retire_schedule_item(
    schedule_item_id: int,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    item = db.get(AttendanceScheduleItem, schedule_item_id)
    if item is None or not item.is_current:
        raise HTTPException(status_code=404, detail="Current schedule item not found")
    if db.get(AttendanceSchedule, item.schedule_id).operational: raise HTTPException(409, "Use the operational schedule editor")
    item.is_current = False
    item.lifecycle_status = "RETIRED"
    item.updated_at = datetime.now()
    schedule = db.get(AttendanceSchedule, item.schedule_id)
    schedule.updated_by = admin.employee_code
    schedule.updated_at = datetime.now()
    db.commit()
    return {"schedule_item_id": schedule_item_id, "status": "RETIRED"}


def create_schedule_override(
    payload: ScheduleOverrideInput,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    assignment = _override_assignment(db, payload)
    override = AttendanceScheduleOverride(
        **payload.model_dump(), target_scope=assignment.target_scope,
        target_id=assignment.target_id, approval_status="PENDING_APPROVAL",
        requested_by=admin.employee_code,
    )
    db.add(override)
    db.commit()
    return {"override_id": override.override_id, "approval_status": override.approval_status}


def update_schedule_override(
    override_id: int, payload: ScheduleOverrideUpdate, request: Request,
    db: Session = Depends(get_db), admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    override = db.get(AttendanceScheduleOverride, override_id)
    if override is None or not override.is_active:
        raise HTTPException(status_code=404, detail="Schedule override not found")
    assignment = _override_assignment(db, payload)
    before = _override_snapshot(override)
    editable = ("schedule_assign_id", "work_date", "day_type", "shift_id", "work_mode",
                "planned_start_time", "planned_end_time", "priority", "reason")
    fields_changed = any(getattr(override, field) != getattr(payload, field) for field in editable)
    if fields_changed and payload.approval_status == "APPROVED":
        raise HTTPException(status_code=409, detail="Changed override must return to pending approval")
    for field in editable:
        setattr(override, field, getattr(payload, field))
    override.target_scope = assignment.target_scope
    override.target_id = assignment.target_id
    override.approval_status = payload.approval_status
    if payload.approval_status == "APPROVED":
        if override.approved_by is None:
            override.approved_by = admin.employee_code
            override.approved_at = datetime.now()
    else:
        override.approved_by = None
        override.approved_at = None
    override.updated_at = datetime.now()
    after = _override_snapshot(override)
    if before == after:
        return {"override_id": override_id, "approval_status": override.approval_status}
    _audit_override(db, admin, request, "SCHEDULE_OVERRIDE_UPDATED", override_id, before, after)
    db.commit()
    return {"override_id": override_id, "approval_status": override.approval_status}


def delete_schedule_override(
    override_id: int, request: Request,
    db: Session = Depends(get_db), admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    override = db.get(AttendanceScheduleOverride, override_id)
    if override is None or not override.is_active:
        raise HTTPException(status_code=404, detail="Schedule override not found")
    before = _override_snapshot(override)
    override.is_active = False
    override.updated_at = datetime.now()
    _audit_override(db, admin, request, "SCHEDULE_OVERRIDE_DELETED", override_id, before, _override_snapshot(override))
    db.commit()
    return {"override_id": override_id, "status": "DELETED"}


@router.patch("/overrides/{override_id}/approval")
def decide_schedule_override(
    override_id: int,
    payload: OverrideApprovalInput,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    override = db.get(AttendanceScheduleOverride, override_id)
    if override is None or not override.is_active:
        raise HTTPException(status_code=404, detail="Schedule override not found")
    if override.approval_status not in {"DRAFT", "PENDING_APPROVAL"}:
        raise HTTPException(status_code=409, detail="Schedule override has already been decided")
    override.approval_status = payload.approval_status
    override.approved_by = admin.employee_code if payload.approval_status == "APPROVED" else None
    override.approved_at = datetime.now() if payload.approval_status == "APPROVED" else None
    override.updated_at = datetime.now()
    db.commit()
    return {"override_id": override.override_id, "approval_status": override.approval_status}


def create_schedule_assignment(
    payload: ScheduleAssignmentInput,
    db: Session = Depends(get_db),
    admin: Employees = Depends(require_hr_or_admin),
) -> dict:
    schedule = db.get(AttendanceSchedule, payload.schedule_id)
    if schedule is None or not schedule.is_active:
        raise HTTPException(status_code=400, detail="Active schedule not found")
    if schedule.operational: raise HTTPException(409, "Use the operational schedule editor")
    targets = {
        "FIELD": FieldModel, "DEPARTMENT": Department, "DIVISION": Divisions,
        "SECTOR": Sector, "ZONE": Zone, "ROUTE": Route,
    }
    if payload.target_scope == "EMPLOYEE":
        target_exists = db.get(Employees, payload.target_id) is not None
    else:
        try:
            target_id = int(payload.target_id)
        except ValueError:
            target_id = -1
        target_exists = target_id > 0 and db.get(targets[payload.target_scope], target_id) is not None
    if not target_exists:
        raise HTTPException(status_code=400, detail="Assignment target not found")
    for location_id in (payload.checkin_location_id, payload.checkout_location_id):
        if location_id is not None and db.get(SiteLocation, location_id) is None:
            raise HTTPException(status_code=400, detail=f"Site {location_id} does not exist")
    items = list(db.scalars(select(AttendanceScheduleItem).where(
        AttendanceScheduleItem.schedule_id == schedule.schedule_id,
        AttendanceScheduleItem.is_current.is_(True),
    )))
    span = 7 if payload.effective_to is None else min((payload.effective_to - payload.effective_from).days + 1, 7)
    required_weekdays = {(payload.effective_from + timedelta(days=offset)).isoweekday() for offset in range(span)}
    weekdays = {item.weekday for item in items if item.match_type == "WEEKDAY"}
    cycle_weekdays = {item.weekday for item in items if item.match_type == "CYCLE_DAY"}
    exact_dates = {item.specific_date for item in items if item.match_type == "DATE"}
    assignment_end = payload.effective_to
    if exact_dates:
        try:
            assignment_end = exact_assignment_end(schedule, payload.effective_from, payload.effective_to, exact_dates)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    elif not required_weekdays.issubset(weekdays or cycle_weekdays):
        raise HTTPException(status_code=400, detail="Schedule has no item for part of the assignment period")
    assignment = AttendanceScheduleAssignment(**payload.model_dump(exclude={"effective_to"}), effective_to=assignment_end, created_by=admin.employee_code)
    try:
        db.add(assignment)
        db.commit()
        return {"schedule_assign_id": assignment.schedule_assign_id, "schedule_id": assignment.schedule_id}
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid schedule assignment") from error
