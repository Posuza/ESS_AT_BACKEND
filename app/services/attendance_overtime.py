from __future__ import annotations

from datetime import date, datetime, time, timedelta


def _punch_datetime(value: str, work_date: date) -> tuple[datetime, bool]:
    cleaned = value.strip()
    if len(cleaned) >= 10 and cleaned[4] == "-" and cleaned[7] == "-":
        return datetime.fromisoformat(cleaned), True
    return datetime.combine(work_date, time.fromisoformat(cleaned)), False


def calculate_overtime_minutes(
    *,
    work_date: date,
    checkin: str | None,
    checkout: str | None,
    shift_start: time | None,
    shift_end: time | None,
    overtime_mode: str | None,
    overtime_start: time | None,
    overtime_end: time | None,
) -> int:
    if not checkin or not checkout or not shift_start or not shift_end or overtime_mode not in {"FIXED", "FLEXIBLE", "ADDITIONAL"}:
        return 0

    try:
        checkin_at, _ = _punch_datetime(checkin, work_date)
        checkout_at, checkout_has_date = _punch_datetime(checkout, work_date)
    except ValueError:
        return 0
    if not checkout_has_date and checkout_at < checkin_at:
        checkout_at += timedelta(days=1)
    if checkout_at <= checkin_at:
        return 0

    shift_end_at = datetime.combine(work_date, shift_end)
    if shift_end <= shift_start:
        shift_end_at += timedelta(days=1)

    if overtime_mode in {"FLEXIBLE", "ADDITIONAL"}:
        # ADDITIONAL is read-only historical terminology.
        overtime_start_at = shift_end_at
        overtime_end_at = checkout_at
    else:
        if overtime_start is None or overtime_end is None:
            return 0
        overtime_start_at = datetime.combine(work_date, overtime_start)
        if overtime_start_at < shift_end_at:
            overtime_start_at += timedelta(days=1)
        overtime_end_at = datetime.combine(overtime_start_at.date(), overtime_end)
        if overtime_end_at <= overtime_start_at:
            overtime_end_at += timedelta(days=1)

    actual_start = max(checkin_at, overtime_start_at)
    actual_end = min(checkout_at, overtime_end_at)
    return max(0, int((actual_end - actual_start).total_seconds() // 60))
