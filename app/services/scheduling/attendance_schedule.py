from __future__ import annotations

from dataclasses import dataclass
import json
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.models.attendance_schedule import (
    AttendanceSchedule,
    AttendanceScheduleAssignment,
    AttendanceScheduleItem,
    AttendanceScheduleOverride,
)
from app.models.employees import Employees
from app.models.route import Route
from app.models.shift import Shift
from .schedule_period import schedule_period_allows


@dataclass(frozen=True)
class AttendancePlan:
    employee_code: str
    work_date: date
    schedule_assign_id: int | None
    schedule_id: int | None
    schedule_item_id: int | None
    override_id: int | None
    day_type: str
    shift_id: int | None
    work_mode: str | None
    checkin_location_id: int | None
    checkout_location_id: int | None
    checkin_location_type: str
    checkout_location_type: str
    reason: str | None
    planned_start_at: datetime | None
    planned_end_at: datetime | None
    schedule_session_id: int | None = None
    snapshot: dict | None = None


def resolve_attendance_plan(
    db: Session,
    employee_code: str,
    work_date: date,
    punch_time: str | None = None,
    session_id: int | None = None,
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

    scopes = {
        "FIELD": str(employee.field_id),
        "DEPARTMENT": str(employee.department_id),
        "DIVISION": str(employee.division_id),
        "EMPLOYEE": employee_code,
    }
    if employee.routes_id is not None:
        scopes["ROUTE"] = str(employee.routes_id)
        route = db.get(Route, employee.routes_id)
        if route is not None:
            if route.sector_id is not None:
                scopes["SECTOR"] = str(route.sector_id)
            if route.zone_id is not None:
                scopes["ZONE"] = str(route.zone_id)

    scope_priority = {
        "FIELD": 1,
        "DEPARTMENT": 2,
        "DIVISION": 3,
        "SECTOR": 4,
        "ZONE": 5,
        "ROUTE": 6,
        "EMPLOYEE": 7,
    }
    scope_matches = lambda model: or_(*(
        (model.target_scope == scope_type) & (model.target_id == scope_id)
        for scope_type, scope_id in scopes.items()
    ))
    # Operational calendars own their target, dates and locations. Keep the old
    # assignment row only as an identity/priority projection for attendance reports.
    legacy_query = (
        select(AttendanceScheduleAssignment, AttendanceSchedule)
        .join(AttendanceSchedule, AttendanceSchedule.schedule_id == AttendanceScheduleAssignment.schedule_id)
        .where(AttendanceSchedule.is_active.is_(True), AttendanceSchedule.lifecycle_status == "PUBLISHED",
            or_(
                (AttendanceSchedule.operational.is_(True)) &
                (AttendanceSchedule.period_start <= work_date) &
                (AttendanceSchedule.period_end >= work_date) & scope_matches(AttendanceSchedule),
                (AttendanceSchedule.operational.is_(False)) &
                (AttendanceScheduleAssignment.is_active.is_(True)) &
                (AttendanceScheduleAssignment.lifecycle_status == "PUBLISHED") &
                (AttendanceScheduleAssignment.effective_from <= work_date) &
                or_(AttendanceScheduleAssignment.effective_to.is_(None), AttendanceScheduleAssignment.effective_to >= work_date) &
                scope_matches(AttendanceScheduleAssignment),
            )
        )
    )
    if db.get_bind().dialect.name == 'sqlite':
        legacy_query = legacy_query.where(text('at_schedule.roster_managed = 0'))
    plan_rows = db.execute(legacy_query).all()
    candidates: list[tuple[AttendanceScheduleAssignment, AttendanceScheduleItem, AttendanceSchedule]] = []
    for assignment, schedule in plan_rows:
        anchor = schedule.period_start if schedule.operational else assignment.effective_from
        if not schedule_period_allows(schedule, work_date, anchor):
            continue
        base_conditions = (
            AttendanceScheduleItem.schedule_id == schedule.schedule_id,
            AttendanceScheduleItem.is_current.is_(True),
            AttendanceScheduleItem.lifecycle_status == "PUBLISHED",
            AttendanceScheduleItem.employee_code.is_(None),
        )
        schedule_item = db.scalar(select(AttendanceScheduleItem).where(
            *base_conditions,
            AttendanceScheduleItem.match_type == "DATE",
            AttendanceScheduleItem.specific_date == work_date,
        ))
        if schedule_item is None and schedule.period_type == "MONTH":
            schedule_item = db.scalar(select(AttendanceScheduleItem).where(
                *base_conditions,
                AttendanceScheduleItem.match_type == "CYCLE_DAY",
                AttendanceScheduleItem.cycle_week == (work_date.day - 1) // 7 + 1,
                AttendanceScheduleItem.weekday == work_date.isoweekday(),
            ))
        if schedule_item is None and schedule.period_type == "WEEK" and schedule.period_count > 1:
            anchor = schedule.period_start or assignment.effective_from
            elapsed_week = (work_date - anchor).days // 7
            cycle_week = elapsed_week + 1
            if schedule.repeat_enabled:
                cycle_week = elapsed_week % schedule.period_count + 1
            if elapsed_week >= 0 and cycle_week <= schedule.period_count:
                schedule_item = db.scalar(select(AttendanceScheduleItem).where(
                    *base_conditions,
                    AttendanceScheduleItem.match_type == "CYCLE_DAY",
                    AttendanceScheduleItem.cycle_week == cycle_week,
                    AttendanceScheduleItem.weekday == work_date.isoweekday(),
                ))
        if schedule_item is None:
            schedule_item = db.scalar(select(AttendanceScheduleItem).where(
                *base_conditions,
                AttendanceScheduleItem.match_type == "WEEKDAY",
                AttendanceScheduleItem.weekday == work_date.isoweekday(),
            ))
        if schedule_item is None:
            continue
        candidates.append((assignment, schedule_item, schedule))

    if candidates:
        assignment, schedule_item, schedule = max(
            candidates,
            key=lambda item: (
                item[1].day_type == "HOLIDAY",
                item[0].priority,
                scope_priority[item[2].target_scope if item[2].operational else item[0].target_scope],
                item[2].period_start if item[2].operational else item[0].effective_from,
                item[0].schedule_assign_id,
            ),
        )
        shared_item = schedule_item
        if schedule.operational:
            individual = db.scalar(select(AttendanceScheduleItem).where(
                AttendanceScheduleItem.schedule_id == schedule.schedule_id,
                AttendanceScheduleItem.is_current.is_(True), AttendanceScheduleItem.lifecycle_status == "PUBLISHED",
                AttendanceScheduleItem.match_type == "DATE", AttendanceScheduleItem.specific_date == work_date,
                AttendanceScheduleItem.employee_code == employee_code))
            if individual is not None:
                schedule_item = individual
        overrides = db.scalars(select(AttendanceScheduleOverride).where(
            AttendanceScheduleOverride.schedule_assign_id == assignment.schedule_assign_id,
            AttendanceScheduleOverride.work_date == work_date,
            AttendanceScheduleOverride.approval_status == "APPROVED",
            AttendanceScheduleOverride.is_active.is_(True),
            scope_matches(AttendanceScheduleOverride),
        )).all()
        override = max(overrides, key=lambda row: (
            row.priority, scope_priority[row.target_scope], row.override_id,
        ), default=None)
        day_type = override.day_type if override else schedule_item.day_type
        shift_id = override.shift_id if override else schedule_item.shift_id
        work_mode = override.work_mode if override else schedule_item.work_mode
        start_time = override.planned_start_time if override and override.planned_start_time else schedule_item.planned_start_time
        end_time = override.planned_end_time if override and override.planned_end_time else schedule_item.planned_end_time
        shift = db.get(Shift, shift_id) if shift_id is not None else None
        if shift is not None:
            start_time = start_time or shift.start_time
            end_time = end_time or shift.end_time
        planned_start_at = datetime.combine(work_date, start_time) if start_time else None
        planned_end_at = datetime.combine(work_date, end_time) if end_time else None
        if planned_start_at and planned_end_at and planned_end_at <= planned_start_at:
            planned_end_at += timedelta(days=1)
        def location(prefix):
            for row in (schedule_item, shared_item, schedule if schedule.operational else assignment):
                kind=getattr(row,prefix+"_location_type",None)
                if kind is not None: return kind,getattr(row,prefix+"_location_id")
            return "UNREGISTERED",None
        ci,ci_id=location("checkin"); co,co_id=location("checkout")
        return AttendancePlan(
            employee_code=employee_code, work_date=work_date,
            schedule_assign_id=assignment.schedule_assign_id,
            schedule_id=assignment.schedule_id, schedule_item_id=schedule_item.schedule_item_id,
            override_id=override.override_id if override else None, day_type=day_type,
            shift_id=shift_id, work_mode=work_mode,
            checkin_location_id=ci_id,
            checkout_location_id=co_id,
            checkin_location_type=ci,
            checkout_location_type=co,
            reason=(override.reason if override else assignment.reason or schedule_item.reason),
            planned_start_at=planned_start_at, planned_end_at=planned_end_at,
        )

    return None


def published_plans(db, employee_code, work_date, session_id=None, historical=False):
    conditions = " AND x.session_id=:sid" if session_id is not None else ""
    if not historical:
        conditions += " AND x.is_current=1 AND x.session_status='PUBLISHED'"
    rows = db.execute(text("""SELECT x.*, i.reason FROM at_schedule_session x
        LEFT JOIN at_schedule_item i ON i.schedule_item_id=x.schedule_item_id
        WHERE x.employee_code=:employee AND x.work_date=:day""" + conditions +
        " ORDER BY x.shift_sequence"), {'employee':employee_code,'day':work_date.isoformat(),'sid':session_id}).mappings().all()
    result=[]
    for row in rows:
        data=dict(row)
        for key in ('shift_rules_snapshot','location_rules_snapshot'):
            data[key]=json.loads(data[key]) if data[key] else None
        result.append(AttendancePlan(employee_code=employee_code, work_date=work_date,
            schedule_assign_id=None, schedule_id=row['schedule_id'], schedule_item_id=row['schedule_item_id'],
            override_id=None, day_type=row['day_type'], shift_id=row['shift_id'], work_mode=row['work_mode'],
            checkin_location_id=row['checkin_location_id'], checkout_location_id=row['checkout_location_id'],
            checkin_location_type=row['checkin_location_type'] or 'UNREGISTERED', checkout_location_type=row['checkout_location_type'] or 'UNREGISTERED',
            reason=row['reason'], planned_start_at=datetime.fromisoformat(str(row['planned_start_at'])) if row['planned_start_at'] else None,
            planned_end_at=datetime.fromisoformat(str(row['planned_end_at'])) if row['planned_end_at'] else None,
            schedule_session_id=row['session_id'], snapshot=data))
    return result
