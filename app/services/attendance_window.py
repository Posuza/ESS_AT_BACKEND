from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta


@dataclass(frozen=True)
class AttendanceWindow:
    start: datetime
    end: datetime
    checkin_open: datetime
    checkin_close: datetime
    checkout_open: datetime
    checkout_close: datetime


def build_attendance_window(shift: object, work_date: date) -> AttendanceWindow:
    start = datetime.combine(work_date, shift.start_time)
    end = datetime.combine(work_date, shift.end_time)
    if shift.crosses_midnight or end <= start:
        end += timedelta(days=1)
    return AttendanceWindow(
        start=start,
        end=end,
        checkin_open=start - timedelta(minutes=shift.checkin_open_before_minutes),
        checkin_close=start + timedelta(minutes=shift.checkin_open_after_minutes),
        checkout_open=end - timedelta(minutes=shift.checkout_open_before_minutes),
        checkout_close=end + timedelta(minutes=shift.checkout_open_after_minutes),
    )


def resolve_punch_time(
    value: datetime,
    work_date: date,
    opened: datetime,
    closed: datetime,
    has_explicit_date: bool,
) -> datetime | None:
    candidates = (
        (value,)
        if has_explicit_date
        else (
            datetime.combine(work_date, value.time()),
            datetime.combine(work_date + timedelta(days=1), value.time()),
        )
    )
    return next((candidate for candidate in candidates if opened <= candidate <= closed), None)


def build_plan_window(db, plan):
    from fastapi import HTTPException
    from app.models.shift import Shift
    if plan is None or plan.day_type != 'WORK' or plan.shift_id is None:
        raise HTTPException(403, 'No scheduled working session')
    if plan.schedule_session_id is not None:
        snapshot=plan.snapshot or {}
        if snapshot.get('emp_shift_code'):
            try:
                start,end=plan.planned_start_at,plan.planned_end_at
                a,b,c,d=(datetime.fromisoformat(str(snapshot[k])) for k in ('checkin_open_at','checkin_close_at','checkout_open_at','checkout_close_at'))
                if not start or not end or end<=start or b<a or d<c: raise ValueError()
                return AttendanceWindow(start,end,a,b,c,d)
            except (KeyError,TypeError,ValueError):
                raise HTTPException(409,'Employee shift has invalid attendance windows')
        rules=snapshot.get('shift_rules_snapshot') or {}
        start,end=plan.planned_start_at,plan.planned_end_at
        try:
            values=[int(rules[k]) for k in ('checkin_open_before_minutes','checkin_open_after_minutes','checkout_open_before_minutes','checkout_open_after_minutes')]
            if not start or not end or end<=start or min(values)<0: raise ValueError()
        except (KeyError,TypeError,ValueError):
            raise HTTPException(409,'Published session has invalid attendance rules')
        a,b,c,d=values
        return AttendanceWindow(start,end,start-timedelta(minutes=a),start+timedelta(minutes=b),end-timedelta(minutes=c),end+timedelta(minutes=d))
    shift=db.get(Shift,plan.shift_id)
    if not shift or not shift.is_active or shift.mark_flag or shift.effective_from>plan.work_date or (shift.effective_to and shift.effective_to<plan.work_date):
        raise HTTPException(403,'No active assigned shift for work date')
    return build_attendance_window(shift,plan.work_date)

# ESS_ATTENDANCE_RECORDING_V5

def recording_cutoff(end, *configured_closes):
    """Bangkok-naive timestamps. Never shorten an explicitly configured close."""
    midnight = datetime.combine(end.date() + timedelta(days=1), datetime.min.time())
    return max(midnight - timedelta(microseconds=1), *(x for x in configured_closes if x is not None)) if any(x is not None for x in configured_closes) else midnight - timedelta(microseconds=1)


def expand_recording_window(normal):
    cutoff = recording_cutoff(normal.end, normal.checkin_close, normal.checkout_close)
    return AttendanceWindow(normal.start, normal.end, normal.checkin_open, cutoff,
                            min(normal.checkin_open, normal.checkout_open), cutoff)


def build_recording_window(db, plan):
    return expand_recording_window(build_plan_window(db, plan))


def build_shift_recording_window(shift, work_date):
    return expand_recording_window(build_attendance_window(shift, work_date))
