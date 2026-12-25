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
            datetime.combine(work_date - timedelta(days=1), value.time()),
            datetime.combine(work_date, value.time()),
            datetime.combine(work_date + timedelta(days=1), value.time()),
        )
    )
    return next((candidate for candidate in candidates if opened <= candidate <= closed), None)


PRE_CHECKIN_MINUTES = 180


def group_window_snapshot(work_date, periods, overtime, duration_type):
    """Calendar day boundary, not a duration measured from the first punch."""
    from fastapi import HTTPException
    if not periods:
        return {"attendance_rules_configured": False}
    if duration_type not in (24,48):
        raise HTTPException(409,"Invalid calendar attendance duration")
    start = datetime.fromisoformat(periods[0]["start_at"])
    end = datetime.fromisoformat(periods[-1]["end_at"])
    cutoff = datetime.combine(work_date, datetime.min.time()) + timedelta(hours=duration_type)
    if end > cutoff or any(datetime.fromisoformat(p["end_at"]) > cutoff for p in overtime):
        raise HTTPException(409,"Scheduled work or fixed overtime exceeds calendar attendance period")
    opened = min([start]+[datetime.fromisoformat(p["start_at"]) for p in overtime]) - timedelta(minutes=PRE_CHECKIN_MINUTES)
    closed = cutoff - timedelta(microseconds=1)
    return {"attendance_rules_configured": True,
            "checkin_open_at": opened.isoformat(), "checkin_close_at": (end - timedelta(microseconds=1)).isoformat(),
            "checkout_open_at": opened.isoformat(), "checkout_close_at": closed.isoformat()}


def build_plan_window(db, plan):
    from fastapi import HTTPException
    if plan is None or plan.day_type != 'WORK' or plan.shift_id is None:
        raise HTTPException(403, 'No scheduled working session')
    if plan.schedule_session_id is not None:
        snapshot=plan.snapshot or {}
        if snapshot.get('assignment_code') and not snapshot.get('attendance_rules_configured'):
            raise HTTPException(409,'Group attendance windows and location rules are not configured')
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
    raise HTTPException(403, 'No active employee shift for work date')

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
    normal = build_plan_window(db, plan)
    if (plan.snapshot or {}).get("assignment_code"):
        return normal
    return expand_recording_window(normal)


def build_shift_recording_window(shift, work_date):
    return expand_recording_window(build_attendance_window(shift, work_date))
