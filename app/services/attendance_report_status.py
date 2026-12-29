from __future__ import annotations

from datetime import date, datetime, time, timedelta
from math import ceil
from zoneinfo import ZoneInfo


def _punch_at(value: str | None, work_date: date, shift_start: datetime) -> datetime | None:
    if not value:
        return None
    try:
        value = str(value)
        if len(value) >= 10 and value[4] == "-" and value[7] == "-":
            result = datetime.fromisoformat(value)
        else:
            result = datetime.combine(work_date, time.fromisoformat(value))
            if result < shift_start - timedelta(hours=12):
                result += timedelta(days=1)
        if result.tzinfo is not None:
            result = result.astimezone(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)
        return result
    except ValueError:
        return None


def attendance_flags(
    *,
    work_date: date,
    shift: object | None,
    checkin: str | None,
    checkout: str | None,
    work_mode: str | None = None,
    now: datetime | None = None,
    recording_closes_at: datetime | None = None,
    expected_work_periods: list[dict] | None = None,
) -> tuple[list[str], int, int]:
    """Classify punches against shift hours, independently of allowed punch windows."""
    flags: list[str] = ["WFH"] if work_mode == "WFH" else []
    if shift is None:
        return flags, 0, 0

    start = datetime.combine(work_date, shift.start_time)
    end = datetime.combine(work_date, shift.end_time)
    if shift.crosses_midnight or end <= start:
        end += timedelta(days=1)
    checkin_at = _punch_at(checkin, work_date, start)
    checkout_at = _punch_at(checkout, work_date, start)
    late_seconds = (
        (checkin_at - start - timedelta(minutes=shift.grace_in_minutes or 0)).total_seconds()
        if checkin_at else 0
    )
    early_seconds = (
        (end - timedelta(minutes=shift.grace_out_minutes or 0) - checkout_at).total_seconds()
        if checkout_at else 0
    )
    if expected_work_periods is not None:
        # Count only required working minutes outside the actual punch;
        # a leave interval in the middle of the day cannot count as late/early.
        periods = [(datetime.fromisoformat(p["start_at"]),datetime.fromisoformat(p["end_at"]))
                   for p in expected_work_periods]
        late_seconds = (sum(max(0,(min(b,checkin_at)-a).total_seconds()) for a,b in periods)
                        - (shift.grace_in_minutes or 0)*60) if checkin_at else 0
        early_seconds = (sum(max(0,(b-max(a,checkout_at)).total_seconds()) for a,b in periods)
                         - (shift.grace_out_minutes or 0)*60) if checkout_at else 0
        if not periods and not checkin and not checkout:
            return flags,0,0
    late_minutes = max(0, ceil(late_seconds / 60))
    early_minutes = max(0, ceil(early_seconds / 60))
    if late_minutes:
        flags.append("LATE")
    if early_minutes:
        flags.append("EARLY")

    current = now or datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)
    if current.tzinfo is not None:
        current = current.astimezone(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)
    cutoff = recording_closes_at or (datetime.combine(end.date() + timedelta(days=1), time.min) - timedelta(microseconds=1))
    if not checkin and checkout:
        flags.append("MISSING_CHECKIN")
    elif checkin and not checkout and current > cutoff:
        flags.append("MISSING_CHECKOUT")
    elif not checkin and not checkout and current > cutoff:
        flags.append("MISSING_PUNCH")
    elif not checkin and not checkout:
        flags.append("UPCOMING")
    elif checkin and checkout and not late_minutes and not early_minutes:
        flags.append("ON_TIME")
    return flags, late_minutes, early_minutes

# ESS_ATTENDANCE_RECORDING_V5

