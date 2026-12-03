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
        if punch_time and len(sessions) > 1:
            clock = datetime.fromisoformat(punch_time if len(punch_time) > 8 else f'{work_date.isoformat()} {punch_time}')
            return min(sessions, key=lambda row: abs((clock - (row.planned_start_at or clock)).total_seconds()))
        return sessions[0]

    return None


def published_plans(db, employee_code, work_date, session_id=None, historical=False):
    conditions = " AND x.day_item_code=:sid" if session_id is not None else ""
    if not historical:
        conditions += " AND x.is_current=1 AND x.status='PUBLISHED'"
    rows = db.execute(text("""SELECT x.*, x.reason_snapshot AS reason FROM at_schedule_day_item x
        WHERE x.employee_code=:employee AND x.work_date=:day""" + conditions +
        " ORDER BY x.shift_sequence"), {'employee':employee_code,'day':work_date.isoformat(),'sid':session_id}).mappings().all()
    result=[]
    for row in rows:
        data=dict(row)
        data['session_version'] = data['version']
        data['session_id'] = data['day_item_code']
        data['shift_id'] = data['shift_code']
        data['schedule_id'] = data['schedule_code']
        data['schedule_item_id'] = data['schedule_item_code']
        for key in ('shift_rules_snapshot','location_rules_snapshot'):
            data[key]=json.loads(data[key]) if data[key] else None
        result.append(AttendancePlan(employee_code=employee_code, work_date=work_date,
            schedule_assign_id=None, schedule_id=row['schedule_code'], schedule_item_id=row['schedule_item_code'],
            override_id=None, day_type=row['day_type'], shift_id=row['shift_code'], work_mode=row['work_mode'],
            checkin_location_id=row['checkin_location_id'], checkout_location_id=row['checkout_location_id'],
            checkin_location_type=row['checkin_location_type'] or 'UNREGISTERED', checkout_location_type=row['checkout_location_type'] or 'UNREGISTERED',
            reason=row['reason'], planned_start_at=datetime.fromisoformat(str(row['planned_start_at'])) if row['planned_start_at'] else None,
            planned_end_at=datetime.fromisoformat(str(row['planned_end_at'])) if row['planned_end_at'] else None,
            schedule_session_id=row['day_item_code'], snapshot=data))
    return result
