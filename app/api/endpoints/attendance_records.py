from __future__ import annotations

import json
from datetime import date, datetime, timedelta, time
from types import SimpleNamespace
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, aliased

from app.api.dependencies import authen
from app.api.dependencies.authorization.context import load_active_context as _active_context
from app.api.endpoints.user.attendance_records import list_attendance_records as list_schedule_aware_records
from app.api.dependencies.authorization.evaluator import decide
from app.api.dependencies.authorization.runtime import _identity
from app.core import get_db
from app.models.action_registry import ActionRegistryRecord
from app.models.attendance_schedule import AttendanceSchedule
from app.models.employees import Employees
from app.models.positions import Position
from app.models.roles import Role
from app.models.shift import Shift
from app.models.site_location import SiteLocation
from app.models.time_record import TimeRecord
from app.models.time_checkout import TimeCheckout
from app.services.attendance_summary import AttendanceSummaryQuery, attendance_summary
from app.services.attendance_overtime import calculate_overtime_minutes
from app.services.attendance_report_status import attendance_flags
from app.services.attendance_schedule import resolve_attendance_plan, published_plans
from app.services.attendance_persistence import recorded_attendance_plan
from app.services.attendance_window import build_attendance_window, build_plan_window
from app.services.attendance_window import build_recording_window, build_shift_recording_window
from app.services.session_attendance import selected_plan
from app.services.time_record import TimeRecordService
from app.api.dependencies.authorization.management_scope import can_manage_employee, resolve_management_scope, visible_management_employee_codes

router = APIRouter(prefix="/attendance", tags=["attendance"])


def _format_time(value: object | None) -> str | None:
    return str(value)[:5] if value is not None else None


def _can_read_employee(db: Session, actor: Employees, employee: Employees) -> bool:
    if actor.employee_code == employee.employee_code:
        return True
    if can_manage_employee(db, actor, employee):
        return True
    role = db.get(Role, actor.role_id)
    if role and role.role_name.strip().lower() in {"hr", "admin", "super admin"}:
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


@router.get("/sessions")
@authen.employee
def get_my_sessions(db: Session = Depends(get_db), actor: Employees = None) -> list[dict]:
    now = datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)
    result = []
    for day in (now.date()-timedelta(days=1), now.date()):
        for plan in published_plans(db, actor.employee_code, day):
            if plan.day_type != "WORK": continue
            window = build_recording_window(db, plan)
            if day != now.date() and window.checkout_close < now: continue
            result.append({"emp_shift_code":plan.schedule_session_id,"emp_shift_log_code":plan.snapshot["emp_shift_log_code"],"session_id":plan.schedule_session_id,"day_code":plan.snapshot.get("day_code"),"day_item_code":plan.snapshot.get("day_item_code"),"day_item_version":plan.snapshot.get("session_version"),"work_date":day.isoformat(),"shift_name":plan.snapshot["shift_name"],"schedule_name":plan.snapshot["schedule_name"],"planned_start_at":window.start.isoformat(),"planned_end_at":window.end.isoformat()})
    return result


@router.get("/context")
@authen.employee
def get_attendance_context(
    work_date: date | None = Query(default=None),
    schedule_session_id: str | None = Query(None),
    emp_shift_code: str | None = Query(None),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    """Return the employee's effective plan and permitted punch locations.

    This is the single read model used by the employee home, punch and
    permitted-location screens.  It deliberately resolves the authenticated
    employee on the server instead of accepting an employee code from the UI.
    """
    if emp_shift_code is not None and schedule_session_id is not None and emp_shift_code != schedule_session_id:
        raise HTTPException(422, "Conflicting employee shift codes")
    schedule_session_id = emp_shift_code or schedule_session_id
    plan = selected_plan(db, actor.employee_code, work_date, schedule_session_id)
    selected_date = plan.work_date if plan else (work_date or datetime.now(ZoneInfo("Asia/Bangkok")).date())
    latest_record = TimeRecordService._get_latest_attendance_time_record_by_employee_raw(db, actor.employee_code, selected_date, plan.schedule_session_id if plan else None)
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
        "emp_shift_code": plan.schedule_session_id if plan else None,
        "emp_shift_log_code": plan.snapshot.get("emp_shift_log_code") if plan and plan.snapshot else None,
        "checkin_used_at": plan.snapshot.get("checkin_used_at") if plan and plan.snapshot else None,
        "checkout_used_at": plan.snapshot.get("checkout_used_at") if plan and plan.snapshot else None,
        "schedule_session_id": plan.schedule_session_id if plan else None,
        "day_code": plan.snapshot.get("day_code") if plan and plan.snapshot else None,
        "day_item_code": plan.snapshot.get("day_item_code") if plan and plan.snapshot else None,
        "day_item_version": plan.snapshot.get("session_version") if plan and plan.snapshot else None,
        "time_record_id": latest_record.time_record_id if latest_record else None,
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
        "checkin_location_code": checkin_site.contract_code if checkin_site else (
            latest_record.checkin_location_type if latest_record else None
        ),
        "checkout_location_code": checkout_site.contract_code if checkout_site else (
            latest_record.checkout_location_type if latest_record else None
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

    schedule = db.get(AttendanceSchedule, plan.schedule_id) if plan.schedule_id else None
    response["schedule_code"] = schedule.schedule_code if schedule else None
    response["schedule_name"] = schedule.schedule_name if schedule else None

    if plan.snapshot:
        response.update(schedule_code=plan.snapshot["schedule_code"], schedule_name=plan.snapshot["schedule_name"])
    if plan.shift_id is not None:
        shift = None if plan.snapshot else db.get(Shift, plan.shift_id)
        if shift is not None or plan.snapshot:
            window = build_recording_window(db, plan) if plan.snapshot else build_shift_recording_window(shift, selected_date)
            normal_window = build_plan_window(db, plan) if plan.snapshot else build_attendance_window(shift, selected_date)
            rules = (plan.snapshot or {}).get("shift_rules_snapshot") or {}
            response.update({
                "shift_name": plan.snapshot["shift_name"] if plan.snapshot else shift.shift_name,
                "shift_start": _format_time(window.start.time()),
                "shift_end": _format_time(window.end.time()),
                "grace_in_minutes": rules.get("grace_in_minutes", 0) if plan.snapshot else shift.grace_in_minutes or 0,
                "grace_out_minutes": rules.get("grace_out_minutes", 0) if plan.snapshot else shift.grace_out_minutes or 0,
                "checkin_open": window.checkin_open.isoformat(),
                "checkin_close": window.checkin_close.isoformat(),
                "normal_checkin_close": normal_window.checkin_close.isoformat(),
                "normal_checkout_open": normal_window.checkout_open.isoformat(),
                "normal_checkout_close": normal_window.checkout_close.isoformat(),
                "checkout_open": window.checkout_open.isoformat(),
                "checkout_close": window.checkout_close.isoformat(),
            })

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
            fallback_code = "SPECIFIED" if location_type == "SPECIFIED" else "UNSPECIFIED"
            fallback_name = (
                "สถานที่ลงทะเบียนที่เข้าเงื่อนไข"
                if location_type == "SPECIFIED"
                else "สถานที่นอกระบบ"
            )
            item = {
                "location_id": location_id,
                "location_type": location_type,
                "contract_code": location.contract_code if location else fallback_code,
                "location_name": location.location_name if location else fallback_name,
                "latitude": float(location.latitude) if location and location.latitude is not None else None,
                "longitude": float(location.longitude) if location and location.longitude is not None else None,
                "radius_meter": location.radius_meter if location else None,
                "grace_meter": location.grace_meter if location else None,
                "location_detail": location.location_detail if location else None,


                "allowed_actions": [],
            }
            if plan.snapshot:
                rule = (plan.snapshot.get("location_rules_snapshot") or {}).get(action.lower()) or {}
                for field in ("latitude", "longitude", "radius_meter", "grace_meter"):
                    item[field] = float(rule[field]) if rule.get(field) is not None else None
                item["location_name"] = rule.get("name") or fallback_name
            locations[key] = item
        item["allowed_actions"].append(action)
    response["allowed_locations"] = list(locations.values())
    return response


@router.get("/records")
@authen.employee
def list_attendance_records(
    scope: Literal["self", "authorized", "management"] = Query(default="authorized"),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = None,
    include_schedule: bool = False,
    team_only: bool = False,
) -> dict:
    if scope == "management" and include_schedule:
        raise HTTPException(status_code=422, detail="Schedule view is not available for management scope")
    if include_schedule:
        return list_schedule_aware_records(scope, from_date, to_date, True, db, actor)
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
    assignments, authorities, policies = _active_context(db) if can_read_staff else ([], {}, {})
    today = datetime.now(ZoneInfo("Asia/Bangkok")).date()
    visible_codes = [actor.employee_code]
    if scope == "authorized":
        visible_codes.extend(visible_management_employee_codes(db, actor))
    role = db.get(Role, actor.role_id)
    is_hr = scope == "authorized" and role is not None and role.role_name.strip().lower() in {"hr", "admin", "super admin"}
    if is_hr:
        visible_codes = list(db.scalars(select(Employees.employee_code).where(Employees.is_active.is_(True))))
    elif can_read_staff:
        for target in db.scalars(select(Employees).where(Employees.is_active.is_(True))):
            if target.employee_code != actor.employee_code and decide(
                actor=_identity(actor), target=_identity(target),
                resource="employee", operation="read", day=today,
                assignments=assignments, authorities=authorities, policies=policies,
            ).result == "ALLOW":
                visible_codes.append(target.employee_code)
    if scope == "management":
        visible_codes = visible_management_employee_codes(db, actor, team_only=team_only)
        if resolve_management_scope(db, actor, team_only=team_only) is None:
            raise HTTPException(status_code=403, detail="No management employee scope")
    visible_codes = list(dict.fromkeys(visible_codes))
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
            TimeRecord.schedule_session_id,
            TimeRecord.employee_code,
            TimeRecord.work_date,
            TimeRecord.checkin,
            TimeRecord.checkout,
            TimeRecord.shift_id,
            TimeRecord.planned_start_at,
            TimeRecord.planned_end_at,
            TimeRecord.planned_work_mode,
            TimeRecord.planned_day_type,
            TimeRecord.planned_overtime_mode,
            TimeRecord.planned_overtime_start_at,
            TimeRecord.planned_overtime_end_at,
            TimeRecord.checkin_remark,
            TimeRecord.checkout_remark,
            TimeRecord.checkin_location_type,
            TimeRecord.checkout_location_type,
            Shift.shift_name.label("shift_name"),
            Shift.start_time.label("scheduled_start"),
            Shift.end_time.label("scheduled_end"),
            Shift.overtime_mode,
            Shift.overtime_start_time,
            Shift.overtime_end_time,
            func.coalesce(checkin_site.contract_code, case((TimeRecord.checkin_location_type == "UNSPECIFIED", "UNSPECIFIED"))).label("checkin_location_code"),
            func.coalesce(checkout_site.contract_code, case((TimeRecord.checkout_location_type == "UNSPECIFIED", "UNSPECIFIED"))).label("checkout_location_code"),
            # ESS_ATTENDANCE_LOCATION_NAMES_V1
            checkin_site.location_name.label("checkin_site_name"),
            checkout_site.location_name.label("checkout_site_name"),
            image_count.label("image_count"),
        )
        .join(Employees, Employees.employee_code == TimeRecord.employee_code)
        .outerjoin(Shift, Shift.shift_id == TimeRecord.shift_id)
        .outerjoin(checkin_site, checkin_site.location_id == TimeRecord.checkin_location_id)
        .outerjoin(checkout_site, checkout_site.location_id == TimeRecord.checkout_location_id)
        .where(TimeRecord.is_void == 0)
        .order_by(TimeRecord.work_date.desc(), func.length(TimeRecord.time_record_id).desc(), TimeRecord.time_record_id.desc())
        .limit(500)
    )
    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(status_code=422, detail="from_date must be on or before to_date")
    if from_date is not None:
        query = query.where(TimeRecord.work_date >= from_date)
    if to_date is not None:
        query = query.where(TimeRecord.work_date <= to_date)

    rows = []
    for index in range(0, len(visible_codes), 400):
        rows.extend(db.execute(query.where(
            TimeRecord.employee_code.in_(visible_codes[index:index + 400])
        )).mappings().all())
    rows.sort(key=lambda row: (str(row["work_date"]), row["time_record_id"]), reverse=True)
    records = []
    for row in rows[:500]:
        record = dict(row)
        shift = db.get(Shift, row["shift_id"]) if row["shift_id"] is not None else None
        if row["schedule_session_id"] is not None:
            plan = recorded_attendance_plan(db, row["time_record_id"], row["employee_code"], row["work_date"], row["schedule_session_id"])
            if plan and plan.planned_start_at and plan.planned_end_at:
                snapshot=plan.snapshot; rules=snapshot["shift_rules_snapshot"] or {}
                start,end=plan.planned_start_at,plan.planned_end_at
                shift=SimpleNamespace(start_time=start.time(),end_time=end.time(),crosses_midnight=end.date()>start.date(),grace_in_minutes=int(rules.get("grace_in_minutes") or 0),grace_out_minutes=int(rules.get("grace_out_minutes") or 0))
                record.update(shift_name=snapshot["shift_name"],scheduled_start=start.time(),scheduled_end=end.time(),overtime_mode=rules.get("overtime_mode"),overtime_start_time=time.fromisoformat(rules["overtime_start_time"]) if rules.get("overtime_start_time") else None,overtime_end_time=time.fromisoformat(rules["overtime_end_time"]) if rules.get("overtime_end_time") else None, work_mode=plan.work_mode, day_type=plan.day_type)
                if row["checkin"]: record["checkin_site_name"]=snapshot.get("checkin_location_name") or record.get("checkin_site_name")
                if row["checkout"]: record["checkout_site_name"]=snapshot.get("checkout_location_name") or record.get("checkout_site_name")
            else:
                # Old imports may only have the immutable fields on the attendance row.
                # Never substitute a newer shift or invent a missing archived grace rule.
                record.update(
                    scheduled_start=row["planned_start_at"].time() if row["planned_start_at"] else None,
                    scheduled_end=row["planned_end_at"].time() if row["planned_end_at"] else None,
                    work_mode=row["planned_work_mode"], day_type=row["planned_day_type"],
                    overtime_mode=row["planned_overtime_mode"],
                    overtime_start_time=row["planned_overtime_start_at"].time() if row["planned_overtime_start_at"] else None,
                    overtime_end_time=row["planned_overtime_end_at"].time() if row["planned_overtime_end_at"] else None,
                )
        for key in ("planned_start_at", "planned_end_at", "planned_work_mode", "planned_day_type", "planned_overtime_mode", "planned_overtime_start_at", "planned_overtime_end_at"):
            record.pop(key, None)
        flags, late_minutes, early_minutes = attendance_flags(
            work_date=row["work_date"], shift=shift,
            checkin=row["checkin"], checkout=row["checkout"], work_mode=record.get("work_mode"),
        )
        overtime_start = record.pop("overtime_start_time")
        overtime_end = record.pop("overtime_end_time")
        overtime_minutes = calculate_overtime_minutes(
            work_date=row["work_date"],
            checkin=row["checkin"],
            checkout=row["checkout"],
            shift_start=record["scheduled_start"],
            shift_end=record["scheduled_end"],
            overtime_mode=record["overtime_mode"],
            overtime_start=overtime_start,
            overtime_end=overtime_end,
        )
        records.append({
            **record,
            "work_date": str(row["work_date"]),
            "scheduled_start": str(record["scheduled_start"])[:5] if record["scheduled_start"] else None,
            "scheduled_end": str(record["scheduled_end"])[:5] if record["scheduled_end"] else None,
            "overtime_minutes": overtime_minutes,
            "status": "MISSING_CHECKIN" if not row["checkin"] else "OPEN" if not row["checkout"] else "RECORDED",
            "source": "ATTENDANCE",
            "day_type": record.get("day_type"),
            "work_mode": record.get("work_mode"),
            "attendance_flags": flags,
            "late_minutes": late_minutes,
            "early_minutes": early_minutes,
            "ot_schedule": None,
            "checkin_location_name": record.get("checkin_site_name")
            or ("ไม่ระบุสถานที่" if row["checkin_location_type"] == "UNSPECIFIED" else None),
            "checkout_location_name": record.get("checkout_site_name")
            or ("ไม่ระบุสถานที่" if row["checkout_location_type"] == "UNSPECIFIED" else None),
        })
    return {"actor": actor.employee_code, "records": records}


@router.get("/management/summary")
@authen.employee
def list_management_attendance_summary(
    from_date: date,
    to_date: date,
    params: AttendanceSummaryQuery = Depends(),
    team_only: bool = False,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return attendance_summary(db, actor, params, from_date, to_date, team_only)


@router.get("/management/records")
@authen.employee
def list_management_attendance_records(
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = None,
    team_only: bool = False,
) -> dict:
    """Compatibility path for authorized attendance management reports."""
    return list_attendance_records(
        scope="management", from_date=from_date, to_date=to_date, db=db, actor=actor, team_only=team_only,
    )


@router.get("/management/employees/{employee_code}/records")
@authen.employee
def list_management_employee_attendance_records(
    employee_code: str,
    from_date: date = Query(...),
    to_date: date = Query(...),
    db: Session = Depends(get_db),
    actor: Employees = None,
    team_only: bool = False,
) -> dict:
    if resolve_management_scope(db, actor, team_only=team_only) is None:
        raise HTTPException(status_code=403, detail="No management employee scope")
    if employee_code != actor.employee_code and employee_code not in visible_management_employee_codes(db, actor, team_only=team_only):
        raise HTTPException(status_code=403, detail="Employee is outside management scope")
    employee = db.get(Employees, employee_code)
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    # Reuse the personal report's schedule resolution for the authorized subject.
    report = list_schedule_aware_records("self", from_date, to_date, True, db, employee)
    return {**report, "actor": actor.employee_code}


@router.get("/personal/records")
@authen.employee
def list_personal_attendance_records(
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    """Compatibility path for personal attendance history, scoped to the actor."""
    return list_attendance_records(
        scope="self", from_date=from_date, to_date=to_date, db=db, actor=actor,
        include_schedule=bool(from_date and to_date),
    )


@router.get("/records/{time_record_id}")
@authen.employee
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
    archived_plan = recorded_attendance_plan(db, record.time_record_code, record.employee_code, record.work_date, record.schedule_session_id)
    snapshot = archived_plan.snapshot if archived_plan else None
    shift = db.get(Shift, record.shift_id) if record.shift_id is not None else None
    position = db.get(Position, employee.position_id) if employee.position_id is not None else None
    schedule_id = record.planned_schedule_id
    schedule = db.get(AttendanceSchedule, schedule_id) if schedule_id is not None else None
    schedule_name = schedule.schedule_name.strip() if schedule and schedule.schedule_name else None
    checkin_site = db.get(SiteLocation, record.checkin_location_id) if record.checkin_location_id else None
    checkout_site = db.get(SiteLocation, record.checkout_location_id) if record.checkout_location_id else None
    checkout_logs = db.scalars(
        select(TimeCheckout)
        .where(TimeCheckout.time_record_id == record.time_record_id)
        .order_by(TimeCheckout.checkout.asc(), TimeCheckout.id.asc())
    ).all()

    def location_detail(site: SiteLocation | None, location_type: str | None, action: str, actual_id=None) -> dict | None:
        rule = ((snapshot or {}).get("location_rules_snapshot") or {}).get(action.lower()) or {}
        if rule and rule.get("id") == actual_id and location_type == rule.get("type"):
            return {"location_id": actual_id, "location_type": location_type, "location_name": rule.get("name") or "สถานที่นอกระบบ", "latitude": rule.get("latitude"), "longitude": rule.get("longitude"), "radius_meter": rule.get("radius_meter"), "grace_meter": rule.get("grace_meter"), "location_detail": None, "allowed_actions": [action]}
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

    def historic_location_name(kind, location_id, site):
        rule = ((snapshot or {}).get("location_rules_snapshot") or {}).get(kind) or {}
        if rule and rule.get("id") == location_id:
            return rule.get("name") or ("สถานที่นอกระบบ" if rule.get("type") == "UNSPECIFIED" else None)
        return site.location_name if site else None

    def checkout_event(log: TimeCheckout) -> dict:
        site = db.get(SiteLocation, log.checkout_location_id) if log.checkout_location_id else None
        return {
            "id": log.id,
            "checkout": log.checkout,
            "checkout_location_name": historic_location_name("checkout", log.checkout_location_id, site),
            "checkout_location": location_detail(site, log.checkout_location_type, "CHECKOUT", log.checkout_location_id),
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
        "schedule_session_id": record.schedule_session_id,
        "schedule_name": snapshot["schedule_name"] if snapshot else (schedule_name or (f"#{schedule_id}" if schedule_id is not None else None)),
        "shift_name": snapshot["shift_name"] if snapshot else (shift.shift_name if shift else None),
        "scheduled_start": _format_time(archived_plan.planned_start_at.time()) if archived_plan and archived_plan.planned_start_at else (_format_time(record.planned_start_at.time()) if record.planned_start_at else (_format_time(shift.start_time) if shift else None)),
        "scheduled_end": _format_time(archived_plan.planned_end_at.time()) if archived_plan and archived_plan.planned_end_at else (_format_time(record.planned_end_at.time()) if record.planned_end_at else (_format_time(shift.end_time) if shift else None)),
        "checkin": record.checkin,
        "checkout": record.checkout,
        "checkin_location_name": historic_location_name("checkin", record.checkin_location_id, checkin_site),
        "checkout_location_name": historic_location_name("checkout", record.checkout_location_id, checkout_site),
        "checkin_location": location_detail(checkin_site, record.checkin_location_type, "CHECKIN", record.checkin_location_id),
        "checkout_location": location_detail(checkout_site, record.checkout_location_type, "CHECKOUT", record.checkout_location_id),
        "checkin_location_code": checkin_site.contract_code if checkin_site else record.checkin_location_type,
        "checkout_location_code": checkout_site.contract_code if checkout_site else record.checkout_location_type,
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


@router.get("/management/records/{time_record_id}")
@authen.employee
def get_management_attendance_record_detail(
    time_record_id: str,
    db: Session = Depends(get_db),
    actor: Employees = None,
    team_only: bool = False,
) -> dict:
    record = db.get(TimeRecord, time_record_id)
    target = db.get(Employees, record.employee_code) if record else None
    if target is None or not can_manage_employee(db, actor, target, team_only=team_only):
        raise HTTPException(status_code=403, detail="Attendance record is outside your management scope")
    return get_attendance_record_detail(
        time_record_id=time_record_id, scope="authorized", db=db, actor=actor,
    )


@router.get("/personal/records/{time_record_id}")
@authen.employee
def get_personal_attendance_record_detail(
    time_record_id: str,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return get_attendance_record_detail(
        time_record_id=time_record_id, scope="self", db=db, actor=actor,
    )

# ESS_GROUP_SHIFT_MODE_V1

# ESS_INNOVATION_SELECTION_V1

# ESS_NAMED_SHIFT_GROUP_V1

# ESS_ATTENDANCE_RECORDING_V5
