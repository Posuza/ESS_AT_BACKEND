from __future__ import annotations

from dataclasses import dataclass
import json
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


def published_plans(db, employee_code, work_date, session_id=None, historical=False, log_code=None):
    from fastapi import HTTPException
    shift=get_table(db,'at_emp_shift')
    stmt=select(shift).where(shift.c.employee_code==employee_code,shift.c.work_date==work_date)
    if session_id is not None:
        stmt=stmt.where(shift.c.emp_shift_code==session_id)
    if not historical:
        stmt=stmt.where(shift.c.status=='ACTIVE')
    rows=db.execute(stmt.order_by(shift.c.planned_start_at,shift.c.emp_shift_code)).mappings().all()
    if not historical:
        return [plan_from_snapshot(_live_snapshot(db, row), employee_code, work_date) for row in rows]
    if not rows:
        return []
    # Archived revisions are read only on explicit historical requests.
    history=get_table(db,'at_emp_shift_log')
    result=[]
    for row in rows:
        live=dict(row)
        lookup=select(history).where(history.c.emp_shift_code==live['emp_shift_code'],history.c.action!='LEGACY_DAY_MIGRATED')
        if log_code:
            lookup=lookup.where(history.c.emp_shift_log_code==log_code)
        log=db.execute(lookup.order_by(history.c.changed_at.desc(),func.length(history.c.emp_shift_log_code).desc(),history.c.emp_shift_log_code.desc()).limit(1)).mappings().first()
        if not log or not log['after_data']:
            raise HTTPException(409,'Employee shift history is missing')
        try:
            snapshot=json.loads(log['after_data']) if isinstance(log['after_data'],str) else log['after_data']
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
            # Older immutable revisions may store the named group only in
            # location_rules_snapshot, rather than the employee shift object.
            # Recover only from the same archived revision, never from live
            # assignments or a different revision.
            for side in ('checkin', 'checkout'):
                key = side + '_group_code'
                if data.get(side + '_location_type') == 'GROUP_ASSIGNMENT' and not data.get(key):
                    rule = locations.get(side) or {}
                    if isinstance(rule, dict) and rule.get('type') == 'GROUP_ASSIGNMENT':
                        group = rule.get('group_code')
                        if isinstance(group, str) and group.strip():
                            data[key] = group.strip()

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
