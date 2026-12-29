"""Personal adjustments are reporting exceptions, not authorizations to punch."""
from datetime import datetime


def _dt(value):
    return datetime.fromisoformat(str(value))


def independent_leave_day(rows):
    """Pure leave records may be reconciled independently of ordered structural adjustments."""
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


def linked_adjustments(db, assignment, code):
    from sqlalchemy import select, or_
    from app.core.table_registry import get_table
    t = get_table(db,"at_emp_shift_adjustment")
    return db.execute(select(t).where(t.c.assignment_code==assignment,
        or_(t.c.from_calendar_item_code==code,t.c.to_calendar_item_code==code))).mappings().all()


def report_leave(db, snapshot):
    """Return current reporting exceptions against the captured master.

    The name is retained for existing API consumers. No historical punch,
    readiness record, or frozen overtime authorization is rewritten.
    """
    if not snapshot or "base_work_periods" not in snapshot:
        return None
    assignment, code = snapshot.get("assignment_code"), snapshot.get("calendar_item_code")
    employee, day = snapshot.get("employee_code"), snapshot.get("work_date")
    if not assignment or not code or not employee or not day:
        return None
    from datetime import date
    from fastapi import HTTPException
    from .schedule_resolver import resolve_schedule
    base = snapshot["base_work_periods"]
    base_ot = snapshot.get("base_overtime_periods",[])
    base_ot_type = snapshot.get("base_ot_type","NONE")
    rows = linked_adjustments(db,assignment,code)
    if not rows:
        return {"expected_work_periods":base,"expected_overtime_periods":base_ot,
                "expected_ot_type":base_ot_type,"leave_periods":[],"leave_minutes":0,
                "leave_adjustment_codes":[],"report_adjustment_codes":[],
                "adjustment_report_conflict":None,"schedule_note":None}
    conflict = None
    try:
        plan = resolve_schedule(db,employee,date.fromisoformat(str(day)))
        if (not plan or plan["assignment_code"] != assignment or plan["calendar_item_code"] != code
            or plan["base_work_periods"] != base or plan["base_overtime_periods"] != base_ot
            or plan["base_ot_type"] != base_ot_type):
            conflict = "Current master no longer matches the recorded attendance plan"
    except HTTPException as exc:
        plan = None
        conflict = str(exc.detail)
    # Do not reinterpret a frozen master under a conflicting or replaced
    # calendar. The original record stays reportable, with explicit warning.
    if conflict:
        return {"expected_work_periods":base,"expected_overtime_periods":base_ot,
                "expected_ot_type":base_ot_type,"leave_periods":[],"leave_minutes":0,
                "leave_adjustment_codes":[],"report_adjustment_codes":[],
                "schedule_note":conflict,"adjustment_report_conflict":conflict}
    applied = set(plan["applied_adjustment_codes"])
    leave_rows = [row for row in rows if row["adjustment_code"] in applied
                  and row["adjustment_type"]=="LEAVE" and row["from_calendar_item_code"]==code]
    _, leave_codes, covered = apply_leave_records(base,leave_rows)
    return {"expected_work_periods":plan["work_periods"],
            "expected_overtime_periods":plan["overtime_periods"],
            "expected_ot_type":plan["ot_type"],
            "leave_periods":covered,
            "leave_minutes":sum(int((_dt(p["end_at"])-_dt(p["start_at"])).total_seconds()//60) for p in covered),
            "leave_adjustment_codes":leave_codes,
            "report_adjustment_codes":plan["applied_adjustment_codes"],
            "adjustment_report_conflict":None,
            "expected_work_without_master_punch_permission":bool(plan["work_periods"] and not base),
            "schedule_note":" / ".join(dict.fromkeys(str(row.get("reason") or "") for row in rows
                                                    if row["adjustment_code"] in applied)) or None}
