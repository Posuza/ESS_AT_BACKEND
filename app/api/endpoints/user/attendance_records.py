from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select, literal
from sqlalchemy.orm import Session, aliased

from app.api.dependencies.employee import employee_required
from app.services.policy_runtime.context import load_active_context as _active_context
from app.services.policy_runtime.evaluator import decide
from app.services.policy_runtime.runtime import _identity
from app.core import get_db
from app.models.action_registry import ActionRegistryRecord
from app.models.employees import Employees
from app.models.positions import Position
from app.models.site_location import SiteLocation
from app.models.time_record import TimeRecord
from app.models.time_checkout import TimeCheckout
from app.services.attendance_report_status import attendance_flags
from app.services.employee_shift_attendance_report import employee_shift_attendance_report
from app.services.attendance_schedule import AttendancePlan, resolve_attendance_plan
from app.services.attendance_window import build_recording_window
from app.services.attendance_persistence import recorded_attendance_plan
from app.services.attendance_overtime import recorded_overtime_minutes
from types import SimpleNamespace
from datetime import time

router = APIRouter(prefix="/attendance", tags=["attendance"])


def _snapshot_shift(plan):
    if not plan or not plan.snapshot or not plan.planned_start_at or not plan.planned_end_at:
        return None
    rules = plan.snapshot.get("shift_rules_snapshot") or {}
    start, end = plan.planned_start_at, plan.planned_end_at
    def as_time(value):
        return time.fromisoformat(str(value)) if value else None
    return SimpleNamespace(shift_name=plan.snapshot.get("shift_name"), start_time=start.time(), end_time=end.time(), crosses_midnight=end.date()>start.date(), grace_in_minutes=int(rules.get("grace_in_minutes") or 0), grace_out_minutes=int(rules.get("grace_out_minutes") or 0), overtime_mode=rules.get("overtime_mode"), overtime_start_time=as_time(rules.get("overtime_start_time")), overtime_end_time=as_time(rules.get("overtime_end_time")))


def _format_time(value: object | None) -> str | None:
    return str(value)[:5] if value is not None else None


def _record_location(site: SiteLocation | None, location_type: str | None, action: str) -> dict | None:
    if site is None and location_type not in ("UNSPECIFIED", "UNSPECIFIED", "GROUP_ASSIGNMENT", "OTHER", "SPECIFIED"):
        return None
    return {
        "location_id": site.location_id if site else None,
        "location_type": "SPECIFIED" if site else "UNSPECIFIED",
        "location_name": site.location_name if site else "สถานที่นอกระบบ",
        "latitude": float(site.latitude) if site else None,
        "longitude": float(site.longitude) if site else None,
        "radius_meter": site.radius_meter if site else None,
        "grace_meter": site.grace_meter if site else None,
        "location_detail": site.location_detail if site else None,


        "allowed_actions": [action],
    }


def _can_read_employee(db: Session, actor: Employees, employee: Employees) -> bool:
    if actor.employee_code == employee.employee_code:
        return True
    action = db.scalar(select(ActionRegistryRecord.action_json).where(
        ActionRegistryRecord.action_code == "employee.read",
        ActionRegistryRecord.is_active.is_(True),
    ))
    try:
        definition = json.loads(action) if action else None
    except (TypeError, ValueError):
        definition = None
    if not (
        isinstance(definition, dict)
        and definition.get("resource") == "employee"
        and definition.get("operation") == "read"
    ):
        return False
    assignments, authorities, policies = _active_context(db)
    return decide(
        actor=_identity(actor),
        target=_identity(employee),
        resource="employee",
        operation="read",
        day=datetime.now(ZoneInfo("Asia/Bangkok")).date(),
        assignments=assignments,
        authorities=authorities,
        policies=policies,
    ).result == "ALLOW"


@router.get("/context")
@employee_required
def get_attendance_context(
    work_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    """Return the employee's effective plan and permitted punch locations.

    This is the single read model used by the employee home, punch and
    permitted-location screens.  It deliberately resolves the authenticated
    employee on the server instead of accepting an employee code from the UI.
    """
    selected_date = work_date or datetime.now(ZoneInfo("Asia/Bangkok")).date()
    plan = resolve_attendance_plan(db, actor.employee_code, selected_date)
    latest_record = db.scalar(
        select(TimeRecord)
        .where(
            TimeRecord.is_void == 0,
            TimeRecord.employee_code == actor.employee_code,
            TimeRecord.work_date == selected_date,
        )
        .order_by(func.length(TimeRecord.time_record_id).desc(), TimeRecord.time_record_id.desc())
        .limit(1)
    )
    checkin_site = (
        db.get(SiteLocation, latest_record.checkin_location_id)
        if latest_record is not None and latest_record.checkin_location_id is not None
        else None
    )
    checkout_site = (
        db.get(SiteLocation, latest_record.checkout_location_id)
        if latest_record is not None and latest_record.checkout_location_id is not None
        else None
    )

    response = {
        "employee_code": actor.employee_code,
        "work_date": selected_date.isoformat(),
        "status": "NO_SCHEDULE" if plan is None else plan.day_type,
        "schedule_assign_id": plan.schedule_assign_id if plan else None,
        "schedule_id": plan.schedule_id if plan else None,
        "schedule_code": None,
        "schedule_name": None,
        "shift_id": plan.shift_id if plan else None,
        "shift_name": None,
        "work_mode": plan.work_mode if plan else None,
        "shift_start": None,
        "shift_end": None,
        "checkin_open": None,
        "checkin_close": None,
        "checkout_open": None,
        "checkout_close": None,
        "checkin": latest_record.checkin if latest_record else None,
        "checkout": latest_record.checkout if latest_record else None,
        "checkin_location_name": checkin_site.location_name if checkin_site else (
            "สถานที่นอกระบบ" if latest_record and latest_record.checkin_location_type == "UNSPECIFIED" else None
        ),
        "checkout_location_name": checkout_site.location_name if checkout_site else (
            "สถานที่นอกระบบ" if latest_record and latest_record.checkout_location_type == "UNSPECIFIED" else None
        ),
        "checkin_record_location": _record_location(
            checkin_site, latest_record.checkin_location_type if latest_record else None, "CHECKIN"
        ),
        "checkout_record_location": _record_location(
            checkout_site, latest_record.checkout_location_type if latest_record else None, "CHECKOUT"
        ),
        "checkin_lat": float(latest_record.checkin_lat) if latest_record and latest_record.checkin_lat is not None else None,
        "checkin_lng": float(latest_record.checkin_lng) if latest_record and latest_record.checkin_lng is not None else None,
        "checkout_lat": float(latest_record.checkout_lat) if latest_record and latest_record.checkout_lat is not None else None,
        "checkout_lng": float(latest_record.checkout_lng) if latest_record and latest_record.checkout_lng is not None else None,
        "reason": plan.reason if plan else None,
        "allowed_locations": [],
    }
    from app.services.attendance_group_gate import permitted_group_sites, policy_group_sites, group_site_payload
    from app.services.attendance_group_gate import effective_group_location_payloads
    response['group_locations']=effective_group_location_payloads(db,actor.employee_code,selected_date)
    from app.services.attendance_group_gate import group_names_by_location, group_name
    group_names_by_site=group_names_by_location(db,actor.employee_code,selected_date)

    from app.services.attendance_group_gate import group_location_statuses
    response['group_location_statuses'] = group_location_statuses(db, actor.employee_code, selected_date)
    if plan is None or plan.day_type != 'WORK':
        return response

    schedule = None
    response["schedule_code"] = schedule.schedule_code if schedule else None
    response["schedule_name"] = schedule.schedule_name if schedule else None

    if plan.shift_id is not None:
        shift = _snapshot_shift(plan)
        if shift is not None:
            window = build_recording_window(db, plan)
            response.update({
                "shift_name": shift.shift_name,
                "shift_start": _format_time(shift.start_time),
                "shift_end": _format_time(shift.end_time),
                "grace_in_minutes": shift.grace_in_minutes or 0,
                "grace_out_minutes": shift.grace_out_minutes or 0,
                "checkin_open": window.checkin_open.isoformat(),
                "checkin_close": window.checkin_close.isoformat(),
                "checkout_open": window.checkout_open.isoformat(),
                "checkout_close": window.checkout_close.isoformat(),
            })

    if (plan.snapshot or {}).get("assignment_code"):
        from app.services.location_authorization import direct_location_payloads
        response["allowed_locations"] = direct_location_payloads(db,actor.employee_code,selected_date)
        return response
    locations: dict[tuple[str, int | None], dict] = {}
    for action, location_type, location_id in (
        ("CHECKIN", plan.checkin_location_type, plan.checkin_location_id),
        ("CHECKOUT", plan.checkout_location_type, plan.checkout_location_id),
    ):
        if location_type in ('GROUP_ASSIGNMENT','MULTI_GROUP_ASSIGNMENT'):
            selected_group=(plan.snapshot or {}).get(action.lower()+'_group_code')
            for site in policy_group_sites(db,actor.employee_code,selected_date,location_type,selected_group):
                key=('SPECIFIED',site.location_id)
                item=locations.setdefault(key,group_site_payload(site))
                item['assignment_status']=response['group_location_statuses'].get(str(site.location_id))
                item['group_names']=group_names_by_site.get(site.location_id, [])
                if action not in item['allowed_actions']: item['allowed_actions'].append(action)
            continue
        key = (location_type, location_id)
        item = locations.get(key)
        if item is None:
            location = db.get(SiteLocation, location_id) if location_id is not None else None
            fallback_name = (
                "สถานที่ลงทะเบียนที่เข้าเงื่อนไข"
                if location_type == "SPECIFIED"
                else "สถานที่นอกระบบ"
            )
            item = {
                "location_id": location_id,
                "location_type": location_type,
                "location_name": location.location_name if location else fallback_name,
                "latitude": float(location.latitude) if location else None,
                "longitude": float(location.longitude) if location else None,
                "radius_meter": location.radius_meter if location else None,
                "grace_meter": location.grace_meter if location else None,
                "location_detail": location.location_detail if location else None,


                "allowed_actions": [],
            }
            locations[key] = item
        item["allowed_actions"].append(action)
    response["allowed_locations"] = list(locations.values())
    return response


@router.get("/personal/records")
@employee_required
def list_personal_attendance_records(
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return list_attendance_records("self", from_date, to_date, bool(from_date and to_date), db, actor)


@router.get("/personal/records/{time_record_id}")
@employee_required
def get_personal_attendance_record_detail(
    time_record_id: str,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return get_attendance_record_detail(time_record_id, "self", db, actor)


@router.get("/records")
@employee_required
def list_attendance_records(
    scope: Literal["self", "authorized"] = Query(default="authorized"),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    include_schedule: bool = Query(default=False),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    if (from_date is None) != (to_date is None) or (from_date and to_date and (to_date < from_date or (to_date - from_date).days > 366)):
        raise HTTPException(status_code=400, detail="Select a valid date range of at most 366 days")
    if include_schedule and (scope != "self" or from_date is None or to_date is None):
        raise HTTPException(status_code=400, detail="Scheduled-day report requires a personal date range")
    if include_schedule:
        return employee_shift_attendance_report(db, actor, from_date, to_date)
    action = db.scalar(select(ActionRegistryRecord.action_json).where(
        ActionRegistryRecord.action_code == "employee.read",
        ActionRegistryRecord.is_active.is_(True),
    ))
    try:
        definition = json.loads(action) if action else None
    except (TypeError, ValueError):
        definition = None
    can_read_staff = scope == "authorized" and (
        isinstance(definition, dict)
        and definition.get("resource") == "employee"
        and definition.get("operation") == "read"
    )
    assignments, authorities, policies = _active_context(db)
    today = datetime.now(ZoneInfo("Asia/Bangkok")).date()
    visible_codes = [actor.employee_code]
    if can_read_staff:
        for target in db.scalars(select(Employees).where(Employees.is_active.is_(True))):
            if target.employee_code != actor.employee_code and decide(
                actor=_identity(actor), target=_identity(target),
                resource="employee", operation="read", day=today,
                assignments=assignments, authorities=authorities, policies=policies,
            ).result == "ALLOW":
                visible_codes.append(target.employee_code)
    checkin_site = aliased(SiteLocation)
    checkout_site = aliased(SiteLocation)
    image_count = sum(
        case((func.nullif(column, "").is_not(None), 1), else_=0)
        for column in (
            TimeRecord.images_checkin_1,
            TimeRecord.images_checkin_2,
            TimeRecord.images_checkout_1,
            TimeRecord.images_checkout_2,
        )
    )
    query = (
        select(
            TimeRecord.time_record_id,
            TimeRecord.shift_id,
            TimeRecord.planned_schedule_assign_id,
            TimeRecord.planned_schedule_id,
            TimeRecord.employee_code,
            func.trim(Employees.first_name + " " + Employees.last_name).label("employee_name"),
            Position.position_name.label("position_name"),
            TimeRecord.work_date,
            TimeRecord.checkin,
            TimeRecord.checkout,
            TimeRecord.checkin_remark,
            TimeRecord.checkout_remark,
            TimeRecord.checkin_location_type,
            TimeRecord.checkout_location_type,
            TimeRecord.checkin_location_id,
            TimeRecord.checkout_location_id,
            literal(None).label("shift_name"),
            literal(None).label("scheduled_start"),
            literal(None).label("scheduled_end"),
            literal(None).label("overtime_mode"),
            TimeRecord.emp_shift_code,
            TimeRecord.planned_start_at,
            TimeRecord.planned_end_at,
            TimeRecord.planned_work_mode,
            TimeRecord.planned_day_type,
            TimeRecord.planned_overtime_mode,
            func.coalesce(checkin_site.location_name, case((TimeRecord.checkin_location_type == "UNSPECIFIED", "สถานที่นอกระบบ"))).label("checkin_location_name"),
            func.coalesce(checkout_site.location_name, case((TimeRecord.checkout_location_type == "UNSPECIFIED", "สถานที่นอกระบบ"))).label("checkout_location_name"),
            image_count.label("image_count"),
        )
        .join(Employees, Employees.employee_code == TimeRecord.employee_code)
        .outerjoin(Position, Position.position_id == Employees.position_id)
        .outerjoin(checkin_site, checkin_site.location_id == TimeRecord.checkin_location_id)
        .outerjoin(checkout_site, checkout_site.location_id == TimeRecord.checkout_location_id)
        .where(TimeRecord.is_void == 0)
        .order_by(TimeRecord.work_date.desc(), func.length(TimeRecord.time_record_id).desc(), TimeRecord.time_record_id.desc())
        .limit(500)
    )
    if from_date is not None and to_date is not None:
        query = query.where(TimeRecord.work_date >= from_date, TimeRecord.work_date <= to_date)
    rows = []
    for index in range(0, len(visible_codes), 400):
        rows.extend(db.execute(query.where(
            TimeRecord.employee_code.in_(visible_codes[index:index + 400])
        )).mappings().all())
    rows.sort(key=lambda row: (str(row["work_date"]), row["time_record_id"]), reverse=True)
    plans = {}
    if include_schedule and from_date is not None and to_date is not None:
        for offset in range((to_date - from_date).days + 1):
            work_date = from_date + timedelta(days=offset)
            plans[work_date] = resolve_attendance_plan(db, actor.employee_code, work_date)

    records = []
    recorded_dates = set()
    ot_policy_cache: dict[tuple[str, date], bool] = {}
    schedule_metadata_cache: dict[tuple[int | None, int | None], dict] = {}

    def schedule_metadata_for(plan: AttendancePlan | None = None, *, assignment_id=None, schedule_id=None) -> dict:
        if plan is not None:
            assignment_id, schedule_id = plan.schedule_assign_id, plan.schedule_id
        key = (assignment_id, schedule_id)
        if key not in schedule_metadata_cache:
            resolved_id = schedule_id
            schedule = None
            name = schedule.schedule_name.strip() if schedule and schedule.schedule_name else None
            fallback_id = resolved_id if resolved_id is not None else assignment_id
            schedule_metadata_cache[key] = {
                "schedule_assign_id": assignment_id,
                "schedule_id": resolved_id,
                "schedule_name": name or (f"#{fallback_id}" if fallback_id is not None else None),
                "schedule_effective_from": None,
                "schedule_effective_to": None,
            }
        return schedule_metadata_cache[key]

    def ot_schedule_for(employee_code: str, work_date: date, shift: object | None) -> str | None:
        if shift is None or shift.overtime_mode != "FIXED" or not shift.overtime_start_time or not shift.overtime_end_time:
            return None
        key = (employee_code, work_date)
        if key not in ot_policy_cache:
            employee = db.get(Employees, employee_code)
            identity = _identity(employee) if employee is not None else None
            ot_policy_cache[key] = bool(identity and decide(
                actor=identity, target=identity, resource="attendance", operation="ot_request",
                day=work_date, assignments=assignments, authorities=authorities, policies=policies,
            ).result in {"ALLOW", "REQUIRE_APPROVAL"})
        if not ot_policy_cache[key]:
            return None
        return f"{_format_time(shift.overtime_start_time)}–{_format_time(shift.overtime_end_time)}"

    for row in rows[:500]:
        record = dict(row)
        recorded_dates.add(row["work_date"])
        plan = recorded_attendance_plan(db, row["time_record_id"], row["employee_code"], row["work_date"], row["emp_shift_code"])
        shift = _snapshot_shift(plan)
        record.update(shift_name=shift.shift_name if shift else None, scheduled_start=shift.start_time if shift else (row["planned_start_at"].time() if row["planned_start_at"] else None), scheduled_end=shift.end_time if shift else (row["planned_end_at"].time() if row["planned_end_at"] else None), overtime_mode=shift.overtime_mode if shift else row["planned_overtime_mode"])
        for key in ("planned_start_at", "planned_end_at", "planned_work_mode", "planned_day_type", "planned_overtime_mode"):
            record.pop(key, None)
        saved_assignment_id = row["planned_schedule_assign_id"]
        saved_schedule_id = row["planned_schedule_id"]
        metadata = schedule_metadata_for(assignment_id=saved_assignment_id, schedule_id=saved_schedule_id) if saved_assignment_id is not None or saved_schedule_id is not None else schedule_metadata_for(plan)
        flags, late_minutes, early_minutes = attendance_flags(
            work_date=row["work_date"], shift=shift,
            checkin=row["checkin"], checkout=row["checkout"],
            work_mode=plan.work_mode if plan else None,
        )
        records.append({
            **record,
            "work_date": str(row["work_date"]),
            "scheduled_start": str(record["scheduled_start"])[:5] if record["scheduled_start"] else None,
            "scheduled_end": str(record["scheduled_end"])[:5] if record["scheduled_end"] else None,
            "ot_schedule": ot_schedule_for(row["employee_code"], row["work_date"], shift),
            "overtime_minutes": recorded_overtime_minutes(db,db.get(TimeRecord,row["time_record_id"]),plan.snapshot if plan else None),
            "day_type": plan.day_type if plan else row["planned_day_type"],
            "work_mode": plan.work_mode if plan else row["planned_work_mode"],
            "attendance_flags": flags,
            "late_minutes": late_minutes,
            "early_minutes": early_minutes,
            "status": "MISSING_CHECKIN" if not row["checkin"] else "OPEN" if not row["checkout"] else "RECORDED",
            "source": "ATTENDANCE",
            **metadata,
        })
    actor_position = db.get(Position, actor.position_id)
    for work_date, plan in plans.items():
        if plan is None or work_date in recorded_dates:
            continue
        shift = _snapshot_shift(plan)
        flags, _, _ = attendance_flags(
            work_date=work_date, shift=shift, checkin=None, checkout=None,
            work_mode=plan.work_mode,
        )
        if plan.day_type == "OFF":
            status = "OFF"
        elif plan.day_type == "HOLIDAY":
            status = "HOLIDAY"
        else:
            status = "MISSING_PUNCH" if "MISSING_PUNCH" in flags else "UPCOMING"
        records.append({
            "time_record_id": None,
            "employee_code": actor.employee_code,
            "employee_name": f"{actor.first_name} {actor.last_name}".strip(),
            "position_name": actor_position.position_name if actor_position else None,
            "work_date": work_date.isoformat(),
            "shift_id": plan.shift_id,
            "shift_name": shift.shift_name if shift else None,
            "scheduled_start": _format_time(plan.planned_start_at.time()) if plan.planned_start_at else None,
            "scheduled_end": _format_time(plan.planned_end_at.time()) if plan.planned_end_at else None,
            "ot_schedule": ot_schedule_for(actor.employee_code, work_date, shift),
            "overtime_mode": shift.overtime_mode if shift else None,
            "overtime_minutes": 0,
            "checkin": None,
            "checkout": None,
            "checkin_remark": None,
            "checkout_remark": None,
            "checkin_location_name": None,
            "checkout_location_name": None,
            "checkin_location_type": None,
            "checkout_location_type": None,
            "checkin_location_id": None,
            "checkout_location_id": None,
            "image_count": 0,
            "day_type": plan.day_type,
            "work_mode": plan.work_mode,
            "attendance_flags": flags if plan.day_type == "WORK" else [],
            "late_minutes": 0,
            "early_minutes": 0,
            "status": status,
            "source": "SCHEDULE",
            **schedule_metadata_for(plan),
        })
    records.sort(key=lambda record: (record["work_date"], record["time_record_id"] or ""), reverse=True)
    records = records[:500]
    return {"actor": actor.employee_code, "records": records}


@router.get("/records/{time_record_id}")
@employee_required
def get_attendance_record_detail(
    time_record_id: str,
    scope: Literal["self", "authorized"] = Query(default="self"),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    record = db.get(TimeRecord, time_record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Attendance record not found")
    employee = db.get(Employees, record.employee_code)
    if employee is None or (
        record.employee_code != actor.employee_code
        and (scope != "authorized" or not _can_read_employee(db, actor, employee))
    ):
        raise HTTPException(status_code=403, detail="Attendance record is outside your authority scope")

    if record.is_void:
        raise HTTPException(status_code=404, detail="Active attendance record not found")
    archived_plan = recorded_attendance_plan(db, record.time_record_id, record.employee_code, record.work_date, record.emp_shift_code)
    shift = _snapshot_shift(archived_plan)
    position = db.get(Position, employee.position_id) if employee.position_id is not None else None
    schedule_id = record.planned_schedule_id
    schedule = None
    schedule_name = schedule.schedule_name.strip() if schedule and schedule.schedule_name else None
    checkin_site = db.get(SiteLocation, record.checkin_location_id) if record.checkin_location_id else None
    checkout_site = db.get(SiteLocation, record.checkout_location_id) if record.checkout_location_id else None
    checkout_logs = db.scalars(
        select(TimeCheckout)
        .where(TimeCheckout.time_record_id == record.time_record_id)
        .order_by(TimeCheckout.checkout.asc(), TimeCheckout.id.asc())
    ).all()

    def checkout_event(log: TimeCheckout) -> dict:
        site = db.get(SiteLocation, log.checkout_location_id) if log.checkout_location_id else None
        return {
            "id": log.id,
            "checkout": log.checkout,
            "checkout_location_name": site.location_name if site else None,
            "checkout_location": _record_location(site, log.checkout_location_type, "CHECKOUT"),
            "checkout_lat": float(log.checkout_lat) if log.checkout_lat is not None else None,
            "checkout_lng": float(log.checkout_lng) if log.checkout_lng is not None else None,
            "checkout_remark": log.checkout_remark,
            "image_path": log.image_path,
        }
    return {
        "time_record_id": record.time_record_id,
        "employee_code": record.employee_code,
        "employee_name": f"{employee.first_name} {employee.last_name}".strip(),
        "position_name": position.position_name if position else None,
        "work_date": record.work_date.isoformat(),
        "schedule_name": schedule_name or (f"#{schedule_id}" if schedule_id is not None else None),
        "shift_name": shift.shift_name if shift else None,
        "scheduled_start": _format_time(shift.start_time) if shift else (_format_time(record.planned_start_at.time()) if record.planned_start_at else None),
        "scheduled_end": _format_time(shift.end_time) if shift else (_format_time(record.planned_end_at.time()) if record.planned_end_at else None),
        "checkin": record.checkin,
        "checkout": record.checkout,
        "checkin_location_name": checkin_site.location_name if checkin_site else None,
        "checkout_location_name": checkout_site.location_name if checkout_site else None,
        "checkin_location": _record_location(checkin_site, record.checkin_location_type, "CHECKIN"),
        "checkout_location": _record_location(checkout_site, record.checkout_location_type, "CHECKOUT"),
        "checkin_lat": float(record.checkin_lat) if record.checkin_lat is not None else None,
        "checkin_lng": float(record.checkin_lng) if record.checkin_lng is not None else None,
        "checkout_lat": float(record.checkout_lat) if record.checkout_lat is not None else None,
        "checkout_lng": float(record.checkout_lng) if record.checkout_lng is not None else None,
        "checkin_remark": record.checkin_remark,
        "checkout_remark": record.checkout_remark,
        "images_checkin": [value for value in (record.images_checkin_1, record.images_checkin_2) if value],
        "images_checkout": [value for value in (record.images_checkout_1, record.images_checkout_2) if value],
        "checkout_events": [checkout_event(log) for log in checkout_logs],
    }

# ESS_GROUP_SHIFT_MODE_V1

# ESS_INNOVATION_SELECTION_V1

# ESS_NAMED_SHIFT_GROUP_V1
