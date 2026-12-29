from __future__ import annotations

from dataclasses import dataclass
import json
from hashlib import sha256
from datetime import date, datetime, timedelta

from app.core.table_registry import get_table
from sqlalchemy import select, Table, MetaData, func
from sqlalchemy.orm import Session

from app.models.employees import Employees


@dataclass(frozen=True)
class AttendancePlan:
    employee_code: str
    work_date: date
    schedule_assign_id: int | None
    schedule_id: str | None
    schedule_item_id: str | None
    override_id: int | None
    day_type: str
    shift_id: str | None
    work_mode: str | None
    checkin_location_id: int | None
    checkout_location_id: int | None
    checkin_location_type: str
    checkout_location_type: str
    reason: str | None
    planned_start_at: datetime | None
    planned_end_at: datetime | None
    schedule_session_id: str | None = None
    snapshot: dict | None = None


def resolve_attendance_plan(
    db: Session,
    employee_code: str,
    work_date: date,
    punch_time: str | None = None,
    session_id: str | None = None,
) -> AttendancePlan | None:
    employee = db.get(Employees, employee_code)
    if employee is None or not employee.is_active:
        return None

    sessions = published_plans(db, employee_code, work_date, session_id=session_id)
    if session_id is not None:
        return sessions[0] if sessions else None
    if sessions:
        # REST rows must never mask a working session in legacy day-level callers.
        working = [row for row in sessions if row.day_type == 'WORK']
        choices = working or sessions
        if punch_time and len(choices) > 1:
            clock = datetime.fromisoformat(punch_time if len(punch_time) > 8 else f'{work_date.isoformat()} {punch_time}')
            return min(choices, key=lambda row: (not (row.planned_start_at and row.planned_end_at and row.planned_start_at <= clock < row.planned_end_at), abs((clock - (row.planned_start_at or clock)).total_seconds())))
        return choices[0]

    return None


# ESS_CANONICAL_LOCATION_HISTORY_V1

def _canonical_location_type(value):
    return {'REGISTERED': 'SPECIFIED', 'UNREGISTERED': 'UNSPECIFIED'}.get(value, value) if isinstance(value, str) else value

def _normalize_location_history(value):
    # In-memory normalization only: never rewrite immutable audit rows.
    if isinstance(value, dict):
        return {key: (_canonical_location_type(item) if key in ('type','location_type','checkin_location_type','checkout_location_type') else _normalize_location_history(item)) for key,item in value.items()}
    if isinstance(value, list):
        return [_normalize_location_history(item) for item in value]
    return value

def _live_snapshot(db, live):
    """Current operations use the shift row and current site definitions only."""
    from app.models.site_location import SiteLocation

    data = _normalize_location_history(dict(live))
    rules = {key: data.get(key) for key in (
        'grace_in_minutes', 'grace_out_minutes', 'work_minutes',
        'break_minutes', 'overtime_mode',
    )}
    for side in ('start', 'end'):
        value = data.get('overtime_' + side + '_at')
        rules['overtime_' + side + '_time'] = (
            datetime.fromisoformat(str(value)).time().isoformat() if value else None
        )
    locations = {}
    for side in ('checkin', 'checkout'):
        kind = data.get(side + '_location_type')
        location_id = data.get(side + '_location_id')
        rule = {
            'type': kind, 'id': location_id,
            'name': data.get(side + '_location_name'),
            'group_code': data.get(side + '_group_code'),
        }
        if kind == 'SPECIFIED' and location_id is not None:
            site = db.get(SiteLocation, location_id)
            # An unavailable site is never treated as an unrestricted location.
            if site is not None and site.is_active and not getattr(site, 'is_deleted', False):
                rule.update(
                    name=site.location_name,
                    latitude=float(site.latitude) if site.latitude is not None else None,
                    longitude=float(site.longitude) if site.longitude is not None else None,
                    radius_meter=site.radius_meter,
                    grace_meter=site.grace_meter,
                )
        locations[side] = rule
    code = data['emp_shift_code']
    data.update(
        emp_shift_log_code=None, session_id=code, day_item_code=code,
        day_code=code.rsplit('-', 1)[0], version=None, session_version=None,
        shift_rules_snapshot=rules, location_rules_snapshot=locations,
        schedule_code=None, schedule_name=data.get('schedule_name') or '',
        reason=data.get('remark'),
    )
    return data


def plan_from_snapshot(data, employee_code, work_date):
    """Convert a current or independently captured attendance snapshot to a plan."""
    def dt(key):
        return datetime.fromisoformat(str(data[key])) if data.get(key) else None

    code = data['emp_shift_code']
    return AttendancePlan(
        employee_code=employee_code, work_date=work_date,
        schedule_assign_id=None, schedule_id=None, schedule_item_id=None,
        override_id=None, day_type=data['shift_type'],
        shift_id=code if data['shift_type'] == 'WORK' else None,
        work_mode=data.get('work_mode'), checkin_location_id=data.get('checkin_location_id'),
        checkout_location_id=data.get('checkout_location_id'),
        checkin_location_type=data.get('checkin_location_type') or 'UNSPECIFIED',
        checkout_location_type=data.get('checkout_location_type') or 'UNSPECIFIED',
        reason=data.get('reason'), planned_start_at=dt('planned_start_at'),
        planned_end_at=dt('planned_end_at'), schedule_session_id=code, snapshot=data,
    )


def group_plans(resolved, employee_code, work_date):
    """Build virtual session snapshots without materializing employee shifts.

    Missing attendance rules are explicitly unconfigured; never infer permission.
    """
    if not resolved:
        return []
    if resolved["employee_code"] != employee_code or resolved["work_date"] != work_date.isoformat():
        raise ValueError("Resolved schedule owner/date mismatch")
    periods = resolved.get("base_work_periods", resolved["work_periods"])
    day_type = "WORK" if periods else resolved.get("base_day_type",resolved["day_type"])
    ot_type = resolved.get("base_ot_type",resolved["ot_type"])
    duration = resolved.get("attendance_duration_type",resolved["duration_type"])
    # One attendance session per day; preserve disjoint intervals in snapshot.
    # OT-only days are not silently treated as authorized working sessions.
    identity = json.dumps([employee_code,work_date.isoformat(),resolved["assignment_code"],
                           resolved["calendar_item_code"]],separators=(",",":"))
    code = "GS" + sha256(identity.encode()).hexdigest()[:48]
    fixed = resolved.get("base_overtime_periods",resolved["overtime_periods"])
    data = {**resolved,"adjusted_work_periods":resolved["work_periods"],"adjusted_day_type":resolved["day_type"],
            "adjusted_overtime_periods":resolved["overtime_periods"],"adjusted_ot_type":resolved["ot_type"],
            "work_periods":periods,"day_type":day_type,"overtime_periods":fixed,
            "duration_type":duration,"ot_type":ot_type,
            "ot_duration":sum(int((datetime.fromisoformat(p["end_at"])-datetime.fromisoformat(p["start_at"])).total_seconds()//60) for p in fixed) if ot_type=="FIXED" else None,
            "flexible_ot_start_at":periods[-1]["end_at"] if ot_type=="FLEXIBLE" and periods else None,
            "attendance_adjustment_codes":[],"personal_adjustments_record_only":True,
            "emp_shift_code":code,"session_id":code,"day_item_code":code,
            "day_code":code,"shift_type":day_type if day_type in {"WORK","OFF","HOLIDAY"} else "REST",
            "emp_shift_log_code":None,"schedule_code":resolved["employee_group_code"],
            "schedule_name":resolved["employee_group_code"],
            "shift_name":resolved.get("shift_name") or resolved.get("group_shift_code") or day_type,
            "planned_start_at":periods[0]["start_at"] if periods else None,
            "planned_end_at":periods[-1]["end_at"] if periods else None,
            "overtime_mode":ot_type,
            "overtime_start_at":periods[-1]["end_at"] if ot_type=="FLEXIBLE" and periods else (fixed[0]["start_at"] if len(fixed)==1 else None),
            "overtime_end_at":fixed[0]["end_at"] if len(fixed)==1 else None,
            "checkin_location_type":"UNCONFIGURED","checkout_location_type":"UNCONFIGURED",
            "shift_rules_snapshot":{"overtime_mode":ot_type},
            "location_rules_snapshot":{},
            "attendance_rules_configured":False}
    from app.services.attendance_window import group_window_snapshot
    data.update(group_window_snapshot(work_date, periods, fixed, duration))
    return [plan_from_snapshot(data,employee_code,work_date)]


def published_plans(db, employee_code, work_date, session_id=None, historical=False, log_code=None):
    from fastapi import HTTPException
    from .schedule_resolver import resolve_attendance_schedule
    if not historical:
        plans = group_plans(resolve_attendance_schedule(db,employee_code,work_date),employee_code,work_date)
        from app.services.location_authorization import uses_direct_locations
        from app.services.location_authorization import direct_location_payloads
        result = []
        for plan in plans:
            if session_id is not None and plan.schedule_session_id != session_id:
                continue
            if plan.day_type == "WORK" and uses_direct_locations(db):
                # Location policy is independent of the group shift. The punch
                # endpoint must still validate current grants and GPS.
                data = dict(plan.snapshot)
                sites = direct_location_payloads(db,employee_code,work_date)
                mode = sites[0]["location_type"] if sites else "UNCONFIGURED"
                data.update(checkin_location_type=mode,
                            checkout_location_type=mode,
                            location_rules_snapshot={
                                side: {"type":mode,"locations":sites}
                                for side in ("checkin","checkout")})
                plan = plan_from_snapshot(data,employee_code,work_date)
            result.append(plan)
        return result
    # Historical lookup only: use immutable audit rows, never a retired live table.
    if session_id is None or log_code is None:
        return []
    history=get_table(db,'at_emp_shift_log')
    log=db.execute(select(history).where(history.c.emp_shift_code==session_id,
        history.c.emp_shift_log_code==log_code)).mappings().first()
    if not log or not log['after_data']:
        return []
    try:
        raw=log['after_data']
        snapshot=json.loads(raw) if isinstance(raw,str) else raw
        data=_normalize_location_history(dict(snapshot.get('emp_shift',snapshot)))
        if data.get('emp_shift_code')!=session_id or data.get('employee_code')!=employee_code or str(data.get('work_date'))!=work_date.isoformat():
            raise ValueError("Historical owner/date mismatch")
        legacy=snapshot.get('legacy_event') or {}
        old=legacy.get('after_data') or {}
        if isinstance(old,str): old=json.loads(old)
        for key in ('shift_rules_snapshot','location_rules_snapshot'):
            value=old.get(key) or snapshot.get(key) or {}
            data[key]=_normalize_location_history(json.loads(value) if isinstance(value,str) else value)
        data['emp_shift_log_code']=log_code
        return [plan_from_snapshot(data,employee_code,work_date)]
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        raise HTTPException(409,'Employee shift history is invalid') from exc

