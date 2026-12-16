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


def calculate_snapshot_overtime_minutes(*, work_date, checkin, checkout, snapshot):
    """Intersect actual attendance with the immutable authorized OT intervals."""
    if not checkin or not checkout or not snapshot:
        return 0
    mode = snapshot.get("ot_type")
    if mode not in {"FIXED", "FLEXIBLE"}:
        return 0
    try:
        actual_start, _ = _punch_datetime(str(checkin), work_date)
        actual_end, dated = _punch_datetime(str(checkout), work_date)
        if not dated and actual_end < actual_start:
            actual_end += timedelta(days=1)
        if actual_end <= actual_start:
            return 0
        if mode == "FLEXIBLE":
            anchor = datetime.fromisoformat(snapshot["flexible_ot_start_at"])
            return max(0, int((actual_end-max(actual_start,anchor)).total_seconds()//60))
        intervals = sorted((datetime.fromisoformat(p["start_at"]),datetime.fromisoformat(p["end_at"]))
                           for p in snapshot["overtime_periods"])
        merged = []
        for start,end in intervals:
            if end <= start:
                return 0
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0],max(end,merged[-1][1]))
            else:
                merged.append((start,end))
        seconds = sum(max(0,(min(actual_end,end)-max(actual_start,start)).total_seconds())
                      for start,end in merged)
        return int(seconds//60)
    except (KeyError,ValueError,TypeError,AttributeError):
        return 0


def recorded_overtime_minutes(db, record, snapshot=None):
    """Latest checkout is a replacement total, never a sum of checkout events."""
    if snapshot is None:
        from app.services.attendance_persistence import recorded_attendance_plan
        plan = recorded_attendance_plan(db,record.time_record_code,record.employee_code,
                                        record.work_date,record.emp_shift_code)
        snapshot = plan.snapshot if plan else None
    if snapshot and snapshot.get("assignment_code"):
        return calculate_snapshot_overtime_minutes(work_date=record.work_date,
                    checkin=record.checkin,checkout=record.checkout,snapshot=snapshot)
    # Existing records retain their captured authorization, using full timestamps.
    mode = record.planned_overtime_mode
    if not record.checkin or not record.checkout or mode not in {"FIXED","FLEXIBLE","ADDITIONAL"}:
        return 0
    if mode == "FIXED":
        start,end = record.planned_overtime_start_at,record.planned_overtime_end_at
        if not start or not end:
            return 0
        rules = {"ot_type":"FIXED","overtime_periods":[{"start_at":start.isoformat(),"end_at":end.isoformat()}]}
    else:
        anchor = record.planned_end_at
        if not anchor:
            return 0
        rules = {"ot_type":"FLEXIBLE","flexible_ot_start_at":anchor.isoformat()}
    return calculate_snapshot_overtime_minutes(work_date=record.work_date,
                checkin=record.checkin,checkout=record.checkout,snapshot=rules)
