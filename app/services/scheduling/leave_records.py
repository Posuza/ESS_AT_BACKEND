"""Personal leave is a recorded exception, not an authorization to punch."""
from datetime import datetime


def _dt(value):
    return datetime.fromisoformat(str(value))


def independent_leave_day(rows):
    """Keep swap, time change and OT dependency chains on the old policy."""
    return all(row.get("adjustment_type") == "LEAVE" for row in rows)


def leave_only_session(snapshot):
    # Older snapshots with complete canonical details can also be reconciled.
    if "independent_leave" in snapshot:
        return snapshot["independent_leave"] is True
    return ("base_work_periods" in snapshot and "adjustments" in snapshot
            and independent_leave_day(snapshot["adjustments"]))


def apply_leave_records(periods, rows):
    """Return remaining work, applied codes and exact covered periods.
    
    An interval must fit entirely within a master period; otherwise it is
    retained for history but does not excuse any attendance. Merge duplicate
    coverage defensively so legacy duplicates cannot double deduct leave.
    """
    master = [(_dt(p["start_at"]), _dt(p["end_at"])) for p in periods]
    covered, applied = [], []
    for row in rows:
        if row.get("adjustment_type") != "LEAVE":
            continue
        try:
            a, b = _dt(row["from_start_at"]), _dt(row["from_end_at"])
        except (KeyError, ValueError, TypeError):
            continue
        if not any(x <= a < b <= y for x, y in master):
            continue
        covered.append((a,b))
        applied.append(row["adjustment_code"])
    merged = []
    for a,b in sorted(covered):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b,merged[-1][1]))
        else:
            merged.append((a,b))
    work = list(master)
    for a,b in merged:
        work = [(x,y) for u,v in work for x,y in
                ((u,min(v,a)),(max(u,b),v)) if x<y]
    serialize = lambda intervals: [{"start_at":a.isoformat(),"end_at":b.isoformat()} for a,b in intervals]
    return serialize(work), applied, serialize(merged)


def schedule_has_checkout(db, employee, day):
    from sqlalchemy import select
    from app.core.table_registry import get_table
    t = get_table(db,"at_time_record")
    return db.execute(select(t.c.employee_code).where(
        t.c.employee_code==employee,t.c.work_date==day,
        t.c.checkout.is_not(None)).limit(1)).first() is not None


def linked_adjustments(db, assignment, code):
    from sqlalchemy import select, or_
    from app.core.table_registry import get_table
    t = get_table(db,"at_emp_shift_adjustment")
    return db.execute(select(t).where(t.c.assignment_code==assignment,
        or_(t.c.from_calendar_item_code==code,t.c.to_calendar_item_code==code))).mappings().all()


def report_leave(db, snapshot):
    """Reconcile current leave records against the captured master, never
    rewrite the punch snapshot or infer a live master for a historical punch.
    Legacy snapshots lacking canonical identity retain their old behavior.
    """
    if not snapshot or not leave_only_session(snapshot):
        return None
    assignment, code = snapshot.get("assignment_code"), snapshot.get("calendar_item_code")
    if not assignment or not code:
        return None
    rows = linked_adjustments(db, assignment, code)
    # A later structural change is not a leave-only correction. Do not
    # reinterpret a historical punch under unrelated new swap/OT rules.
    if not independent_leave_day(rows):
        return None
    remaining, applied, covered = apply_leave_records(snapshot.get("base_work_periods",[]),rows)
    return {"expected_work_periods":remaining,
            "leave_periods":covered,
            "leave_minutes":sum(int((_dt(p["end_at"])-_dt(p["start_at"])).total_seconds()//60) for p in covered),
            "leave_adjustment_codes":applied,
            "schedule_note":" / ".join(dict.fromkeys(str(r.get("reason") or "") for r in rows
                                                    if r["adjustment_code"] in applied)) or None}
