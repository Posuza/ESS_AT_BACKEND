from __future__ import annotations

from dataclasses import dataclass
import json
from datetime import date, datetime, timedelta

from sqlalchemy import text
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

def published_plans(db, employee_code, work_date, session_id=None, historical=False, log_code=None):
    from fastapi import HTTPException
    conditions = " AND x.emp_shift_code=:sid" if session_id is not None else ""
    if not historical:
        conditions += " AND x.status='ACTIVE'"
    rows = db.execute(text("SELECT x.* FROM at_emp_shift x WHERE x.employee_code=:employee AND x.work_date=:day" + conditions + " ORDER BY x.planned_start_at,x.emp_shift_code"),
        {'employee':employee_code,'day':work_date.isoformat(),'sid':session_id}).mappings().all()
    result=[]
    for row in rows:
        live=dict(row)
        log=db.execute(text("SELECT * FROM at_emp_shift_log WHERE emp_shift_code=:key AND action!='LEGACY_DAY_MIGRATED'" + (" AND emp_shift_log_code=:log" if log_code else "") + " ORDER BY changed_at DESC, CAST(substr(emp_shift_log_code,4) AS " + ('UNSIGNED' if db.get_bind().dialect.name=='mysql' else 'INTEGER') + ") DESC LIMIT 1"), {'key':live['emp_shift_code'],'log':log_code}).mappings().first()
        if not log or not log['after_data']:
            raise HTTPException(409,'Employee shift history is missing')
        try:
            snapshot=json.loads(log['after_data'])
            legacy=snapshot.get('legacy_event') or {}
            old=legacy.get('after_data') or {}
            if isinstance(old,str): old=json.loads(old)
            frozen=snapshot.get('emp_shift',snapshot)
            if frozen.get('emp_shift_code') != live['emp_shift_code']:
                raise ValueError('shift identity')
            data=_normalize_location_history(dict(frozen if historical else live))
            if data.get('employee_code')!=employee_code or str(data.get('work_date'))!=work_date.isoformat():
                raise ValueError('shift owner/date')
            rules=old.get('shift_rules_snapshot') or snapshot.get('shift_rules_snapshot') or {}
            locations=old.get('location_rules_snapshot') or snapshot.get('location_rules_snapshot') or {}
            if isinstance(rules,str): rules=json.loads(rules)
            if isinstance(locations,str): locations=json.loads(locations)
            locations=_normalize_location_history(locations)
        except (ValueError,TypeError,AttributeError):
            raise HTTPException(409,'Employee shift history is invalid')
        def dt(k): return datetime.fromisoformat(str(data[k])) if data.get(k) else None
        # Old wire fields remain aliases during frontend migration; never store legacy IDs.
        code=live['emp_shift_code']
        rules.update({k:data.get(k) for k in ('grace_in_minutes','grace_out_minutes','work_minutes','break_minutes','overtime_mode')})
        data.update(emp_shift_log_code=log['emp_shift_log_code'],session_id=code,day_item_code=code,day_code=code.rsplit('-',1)[0],
            version=legacy.get('new_version'),session_version=legacy.get('new_version'),shift_rules_snapshot=rules,location_rules_snapshot=locations,
            schedule_code=None,schedule_name=old.get('schedule_name') or '',reason=old.get('reason_snapshot'))
        result.append(AttendancePlan(employee_code=employee_code,work_date=work_date,schedule_assign_id=None,schedule_id=None,schedule_item_id=None,override_id=None,
            day_type=data['shift_type'],shift_id=code if data['shift_type']=='WORK' else None,work_mode=data.get('work_mode'),
            checkin_location_id=data.get('checkin_location_id'),checkout_location_id=data.get('checkout_location_id'),
            checkin_location_type=data.get('checkin_location_type') or 'UNSPECIFIED',checkout_location_type=data.get('checkout_location_type') or 'UNSPECIFIED',
            reason=data.get('reason'),planned_start_at=dt('planned_start_at'),planned_end_at=dt('planned_end_at'),schedule_session_id=code,snapshot=data))
    return result
