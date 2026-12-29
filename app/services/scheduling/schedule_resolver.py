"""Resolve a working day from group calendar and individual adjustments.

Bangkok-local naive timestamps. This is planning, not punch authorization:
the approved shift schema does not yet specify punch windows or location rules.
"""
from datetime import date, datetime, time, timedelta
from sqlalchemy import select, or_
from fastapi import HTTPException
from app.core.table_registry import get_table
from app.core.clock import business_now
from .leave_records import independent_leave_day, apply_leave_records


def dt(value):
    return datetime.fromisoformat(str(value)) if value is not None else None


def adjustment_is_unstarted(row, dates, current_minute):
    """True only before every affected interval, using Bangkok-local minutes.

    Without an explicit start, retain the future-calendar-date restriction.
    Prior calendar dates remain locked, including prior-day overnight plans.
    """
    current_minute = current_minute.replace(second=0, microsecond=0)
    today = current_minute.date()
    timed = {}
    for side in ("from", "to"):
        code = row.get(side + "_calendar_item_code")
        if not code:
            continue
        work_date = dates.get(code)
        if work_date is None:
            return False
        work_date = date.fromisoformat(str(work_date))
        if work_date < today:
            return False
        start = dt(row.get(side + "_start_at"))
        if start is not None:
            if start.replace(second=0, microsecond=0) <= current_minute:
                return False
            timed[code] = True
        else:
            timed.setdefault(code, False)
    if not timed:
        return False
    # Keep off-day replacement and untimed OT changes future-date-only, even
    # when another side has an explicit time.
    future_only = (row.get("adjustment_type") == "OFF_DAY_SWAP" or row.get("ot_mode") == "FLEXIBLE" or
                  (row.get("adjustment_type") in ("OT_CHANGE", "OT_CANCEL")
                   and not row.get("from_start_at")))
    return all(
        date.fromisoformat(str(dates[code])) > today or (has_start and not future_only)
        for code, has_start in timed.items()
    )


def schedule_has_history(db, employee, *, days=None, from_date=None):
    """Existing attendance/readiness protection, shared by read and write guards."""
    for name in ("at_time_record", "at_work_readiness"):
        t = get_table(db, name)
        stmt = select(t.c.employee_code).where(t.c.employee_code == employee)
        if days is not None:
            stmt = stmt.where(t.c.work_date.in_(days))
        elif from_date is not None:
            stmt = stmt.where(t.c.work_date >= from_date)
        else:
            raise ValueError("Schedule protection requires a date scope")
        # Cancelled records and readiness history also preserve schedule identity.
        if db.execute(stmt.limit(1)).first():
            return True
    return False


def clock(value):
    # MySQL drivers may return TIME as timedelta rather than datetime.time.
    if isinstance(value, time):
        return value
    if isinstance(value, timedelta):
        if not timedelta(0) <= value < timedelta(days=1):
            raise HTTPException(409, "Invalid shift clock")
        return (datetime.min + value).time()
    try:
        return time.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise HTTPException(409, "Invalid shift clock") from exc


def shift_catalog_row(row):
    """Stable HH:MM:SS clocks for both MySQL TIME and SQLite TIME."""
    data = dict(row)
    for key in ("plan_check_in", "plan_check_out"):
        data[key] = clock(data[key]).isoformat()
    return data


def shift_interval(db, shift, work_date):
    """Use the immutable same-version full shift to anchor overnight second halves."""
    a = datetime.combine(work_date, clock(shift["plan_check_in"]))
    b = datetime.combine(work_date, clock(shift["plan_check_out"]))
    if b <= a:
        b += timedelta(days=1)
    if shift["work_period"] == "HALF_SECOND" and int(shift["duration_type"]) == 48:
        suffix = "-HALF-SECOND-" + shift["version"]
        code = shift["group_shift_code"]
        if not code.endswith(suffix):
            raise HTTPException(409, "Invalid second-half shift identity")
        full_code = code[:-len(suffix)] + "-FULL-" + shift["version"]
        table = get_table(db, "at_group_shift")
        full = db.execute(select(table).where(table.c.group_shift_code == full_code)).mappings().first()
        if not full or full["work_period"] != "FULL" or int(full["duration_type"]) != 48:
            raise HTTPException(409, "Matching full shift version is required for overnight second half")
        # Same-version full row is a clock anchor, not a live calendar reference.
        first,last = shift_interval(db,full,work_date)
        candidates = [(a,b), (a+timedelta(days=1),b+timedelta(days=1))]
        valid = [(x,y) for x,y in candidates if first <= x < y <= last]
        if len(valid) != 1:
            raise HTTPException(409, "Second-half interval does not fit its full shift version")
        a,b = valid[0]
    return a,b


def subtract(periods, start, end):
    if start is None or end is None or end <= start:
        raise HTTPException(409, "Invalid adjustment interval")
    result = []
    for a, b in periods:
        if end <= a or start >= b:
            result.append((a, b))
        else:
            if a < start:
                result.append((a, start))
            if end < b:
                result.append((end, b))
    return result


def combine(periods):
    result = []
    for a, b in sorted(periods):
        if a is None or b is None or b <= a:
            raise HTTPException(409, "Invalid working interval")
        if result and a < result[-1][1]:
            raise HTTPException(409, "Overlapping working intervals")
        if result and a == result[-1][1]:
            result[-1] = (result[-1][0], b)
        else:
            result.append((a, b))
    return result


def apply_adjustments(code, work, overtime, adjustments, *, flexible=False, return_mode=False):
    """Apply each adjustment to the result of its predecessors."""
    work, overtime = list(work), list(overtime)
    # OT changes apply in creation order, so existing added OT can be changed.
    def sequence(row):
        code = str(row.get("adjustment_code", ""))
        return (str(row.get("created_at") or ""), int(code[3:]) if code.startswith("ADJ") and code[3:].isdigit() else 0, code)
    adjustments = sorted(adjustments, key=sequence)
    for row in adjustments:
        kind = row["adjustment_type"]
        source = row["from_calendar_item_code"] == code
        target = row["to_calendar_item_code"] == code
        if kind not in {"LEAVE", "DAY_SWAP", "TIME_SWAP", "SHIFT_SWAP",
                        "TIME_CHANGE", "OT_ADD", "OT_CHANGE", "OT_CANCEL", "OFF_DAY_SWAP"}:
            raise HTTPException(409, "Unsupported schedule adjustment")
        if source and kind in {"LEAVE", "DAY_SWAP", "TIME_SWAP", "SHIFT_SWAP", "TIME_CHANGE"}:
            a, b = dt(row["from_start_at"]), dt(row["from_end_at"])
            if not a or not b or not any(x <= a and b <= y for x,y in work):
                raise HTTPException(409, "Source working interval is not available")
            work = subtract(work, a, b)
        if target and kind in {"DAY_SWAP", "TIME_SWAP", "SHIFT_SWAP", "TIME_CHANGE"}:
            work = combine(work + [(dt(row["to_start_at"]), dt(row["to_end_at"]))])
        if source and kind == "OFF_DAY_SWAP":
            if work or overtime or flexible:
                raise HTTPException(409, "Original day off is no longer available")
            work = combine([(dt(row["from_start_at"]), dt(row["from_end_at"]))])
        if target and kind == "OFF_DAY_SWAP":
            a,b = dt(row["to_start_at"]),dt(row["to_end_at"])
            if work != [(a,b)] or overtime or flexible:
                raise HTTPException(409, "Replacement day must be a complete working day without OT")
            work = []
        if source and kind in {"OT_CHANGE", "OT_CANCEL"}:
            a, b = dt(row["from_start_at"]), dt(row["from_end_at"])
            if flexible and a is None and b is None:
                flexible = False
            elif not a or not b or not any(x <= a and b <= y for x,y in overtime):
                raise HTTPException(409, "Source overtime interval is not available")
            else:
                overtime = subtract(overtime, a, b)
        if target and kind in {"OT_ADD", "OT_CHANGE"}:
            if row["ot_mode"] == "FLEXIBLE":
                if flexible or overtime or row["ot_duration"] is not None or row["to_start_at"] is not None or row["to_end_at"] is not None:
                    raise HTTPException(409, "Flexible OT cannot coexist with fixed OT or a duration limit")
                flexible = True
                continue
            if row["ot_mode"] != "FIXED" or flexible:
                raise HTTPException(409, "Invalid or conflicting overtime mode")
            a, b = dt(row["to_start_at"]), dt(row["to_end_at"])
            if not a or not b or (b-a).total_seconds() != int(row["ot_duration"] or 0)*60:
                raise HTTPException(409, "Invalid fixed overtime duration")
            overtime = combine(overtime + [(a, b)])
    work = combine(work)
    overtime = combine(overtime)
    if any(a < d and c < b for a,b in work for c,d in overtime):
        raise HTTPException(409, "Overtime overlaps working interval")
    if flexible and not work:
        raise HTTPException(409, "Flexible OT requires a working period")
    if return_mode:
        return work, overtime, "FLEXIBLE" if flexible else ("FIXED" if overtime else "NONE")
    return work, overtime


def adjustment_fits_master(row, masters):
    """Validate recorded intervals against calendar identities and bounds.

    An inbound DAY/TIME swap can record work on an ordinary day off.
    Additional OT is not limited to pre-existing OT, but may not overlap
    working time (the ordered adjustment replay enforces that constraint).
    Neither exception authorizes a punch.
    """
    kind = row["adjustment_type"]
    for side in ("from", "to"):
        code = row.get(side + "_calendar_item_code")
        if not code:
            continue
        master = masters.get(code)
        if not master:
            return False
        working = master["base_day_type"].startswith("WORK_")
        inbound_off = (side == "to" and kind in {"DAY_SWAP","TIME_SWAP","SHIFT_SWAP"}
                       and master["base_day_type"] == "OFF")
        if not working and not inbound_off:
            return False
        try:
            a, b = dt(row.get(side + "_start_at")), dt(row.get(side + "_end_at"))
        except (TypeError, ValueError):
            return False
        if kind.startswith("OT_") or inbound_off:
            if a is None and b is None:
                if kind.startswith("OT_"):
                    continue  # source availability/mode checked by ordered replay
                return False
            boundary = datetime.combine(date.fromisoformat(master["work_date"]), time.min)
            duration = 48 if inbound_off else master["duration_type"]
            if a is None or b is None or not boundary <= a < b <= boundary+timedelta(hours=duration) or b-a>timedelta(hours=24):
                return False
            continue
        if a is None or b is None or not any(dt(p["start_at"]) <= a < b <= dt(p["end_at"]) for p in master["base_work_periods"]):
            return False
    return True


def _resolve_schedule(db, employee_code: str, work_date: date, *, base_only=False):
    assignments = get_table(db, "at_employee_group_assignment")
    groups = get_table(db, "at_employee_group")
    calendar = get_table(db, "at_calendar_item")
    shifts = get_table(db, "at_group_shift")
    adjustments = None if base_only else get_table(db, "at_emp_shift_adjustment")
    start = datetime.combine(work_date, time.min)
    rows = db.execute(select(assignments).where(
        assignments.c.employee_code == employee_code,
        assignments.c.is_active == 1,
        assignments.c.effective_at <= start,
        or_(assignments.c.terminated_at.is_(None), assignments.c.terminated_at > start)
    )).mappings().all()
    if not rows:
        return None
    if len(rows) != 1:
        raise HTTPException(409, "Overlapping employee assignments")
    assignment = rows[0]
    group = db.execute(select(groups).where(
        groups.c.employee_group_code == assignment["employee_group_code"],
        groups.c.is_active == 1)).mappings().first()
    if not group:
        raise HTTPException(409, "Employee group unavailable")
    items = db.execute(select(calendar).where(
        calendar.c.employee_group_code == group["employee_group_code"],
        calendar.c.work_date == work_date)).mappings().all()
    if not items:
        return None
    if len(items) != 1:
        raise HTTPException(409, "Duplicate calendar item")
    item = items[0]
    code = item["calendar_item_code"]
    work, overtime = [], []
    shift = None
    flexible = False
    if item["day_type"] in {"WORK_FULL", "WORK_HALF_FIRST", "WORK_HALF_SECOND"}:
        shift = db.execute(select(shifts).where(
            shifts.c.group_shift_code == item["group_shift_code"])).mappings().first()
        if not shift:
            raise HTTPException(409, "Missing group shift version")
        if dt(shift["effective_at"]).date() > work_date or (
            shift["terminated_at"] and dt(shift["terminated_at"]).date() <= work_date
        ):
            raise HTTPException(409, "Shift version not effective on work date")
        expected = {"WORK_FULL":"FULL", "WORK_HALF_FIRST":"HALF_FIRST",
                    "WORK_HALF_SECOND":"HALF_SECOND"}[item["day_type"]]
        if shift["work_period"] != expected:
            raise HTTPException(409, "Calendar and shift period mismatch")
        a,b = shift_interval(db,shift,work_date)
        work = [(a,b)]
        if shift["ot_type"] == "FIXED":
            minutes = int(shift["ot_duration"] or 0)
            if minutes <= 0:
                raise HTTPException(409, "Invalid fixed overtime duration")
            overtime = [(b,b+timedelta(minutes=minutes))]
        elif shift["ot_type"] == "FLEXIBLE":
            if shift["ot_duration"] is not None:
                raise HTTPException(409, "Flexible OT must not have a duration limit")
            flexible = True
        elif shift["ot_type"] != "NONE":
            raise HTTPException(409, "Unsupported base overtime mode")
    elif item["day_type"] not in {"OFF","HOLIDAY"} or item["group_shift_code"]:
        raise HTTPException(409, "Invalid calendar day type")
    changes = db.execute(select(adjustments).where(
        adjustments.c.assignment_code == assignment["assignment_code"],
        or_(adjustments.c.from_calendar_item_code == code,
            adjustments.c.to_calendar_item_code == code)
    ).order_by(adjustments.c.adjustment_code)).mappings().all() if adjustments is not None else []
    base_work = list(work)
    base_overtime = list(overtime)
    base_flexible = flexible
    masters = {}
    if changes:
        linked = {r[k] for r in changes for k in ("from_calendar_item_code","to_calendar_item_code") if r[k]}
        for linked_code, linked_date in db.execute(select(calendar.c.calendar_item_code, calendar.c.work_date).where(calendar.c.calendar_item_code.in_(linked))).all():
            master = _resolve_schedule(db, employee_code, date.fromisoformat(str(linked_date)), base_only=True)
            if master and master["calendar_item_code"] == linked_code:
                masters[linked_code] = master
    independent_leave = independent_leave_day(changes)
    applicable = [r for r in changes if adjustment_fits_master(r, masters)]
    if independent_leave:
        # Pure leave changes reporting only. In particular full-day leave
        # must not remove an employee's master-authorized punch session.
        remaining, applied_codes, _ = apply_leave_records(
            [{"start_at":a.isoformat(),"end_at":b.isoformat()} for a,b in base_work], applicable)
        applicable = [r for r in applicable if r["adjustment_code"] in applied_codes]
        work = [(dt(p["start_at"]),dt(p["end_at"])) for p in remaining]
        ot_type = "FLEXIBLE" if base_flexible and base_work else ("FIXED" if overtime else "NONE")
    else:
        work, overtime, ot_type = apply_adjustments(code, work, overtime, applicable, flexible=flexible, return_mode=True)
    inactive = {r["adjustment_code"] for r in changes} - {r["adjustment_code"] for r in applicable}
    removed = list(base_work)
    for a,b in work:
        removed = subtract(removed,a,b)
    linked_codes = {r[k] for r in changes for k in ("from_calendar_item_code","to_calendar_item_code") if r[k]}
    linked_dates = dict(db.execute(select(calendar.c.calendar_item_code,calendar.c.work_date).where(calendar.c.calendar_item_code.in_(linked_codes))).all()) if linked_codes else {}
    details = [{**{k:(v.isoformat() if isinstance(v,(date,datetime)) else v) for k,v in r.items()}, "from_date":str(linked_dates.get(r["from_calendar_item_code"])) if r["from_calendar_item_code"] in linked_dates else None,
                "to_date":str(linked_dates.get(r["to_calendar_item_code"])) if r["to_calendar_item_code"] in linked_dates else None} for r in changes]
    # Attribute final periods to the latest applicable adjustment first.
    # Keep raw adjustment records intact for audit and replay.
    remaining_work, remaining_removed = list(work), list(removed)
    def sequence(row):
        key = str(row["adjustment_code"])
        return (str(row.get("created_at") or "").replace(" ","T"), int(key[3:]) if key.startswith("ADJ") and key[3:].isdigit() else 0, key)
    def claim(periods, a, b):
        if a is None or b is None:
            return [], periods
        matched = [(max(x,a),min(y,b)) for x,y in periods if max(x,a)<min(y,b)]
        return matched, subtract(periods,a,b)
    def serialize(values):
        return [{"start_at":a.isoformat(),"end_at":b.isoformat()} for a,b in values]
    details.sort(key=sequence)
    current_minute = business_now().replace(second=0, microsecond=0)
    team_adjustment_allowed = not base_only and work_date >= current_minute.date()
    for index in range(len(details)-1,-1,-1):
        row = details[index]
        kind = row["adjustment_type"]
        source = row["from_calendar_item_code"] == code
        target = row["to_calendar_item_code"] == code
        inbound = source if kind == "OFF_DAY_SWAP" else target
        working, nonworking = [], []
        row.pop("is_used", None)  # old SQLite/MySQL schemas remain readable
        row["master_compatible"] = row["adjustment_code"] not in inactive
        row["independent_leave"] = independent_leave and kind == "LEAVE"
        keys = {row["from_calendar_item_code"],row["to_calendar_item_code"]}-{None}
        later_dependency = not row["independent_leave"] and any(
            keys.intersection({later["from_calendar_item_code"],later["to_calendar_item_code"]})
            for later in details[index+1:])
        # Both sides must be considered, even when rendering the source date.
        if not row["independent_leave"] and not later_dependency:
            siblings = db.execute(select(adjustments).where(
                adjustments.c.assignment_code==assignment["assignment_code"],
                or_(adjustments.c.from_calendar_item_code.in_(keys),adjustments.c.to_calendar_item_code.in_(keys))
            )).mappings().all()
            later_dependency = any(sequence(sibling)>sequence(row) for sibling in siblings)
        row["hr_editable"] = not later_dependency
        row["is_editable"] = (not later_dependency and adjustment_is_unstarted(row, linked_dates, current_minute))
        if not row["master_compatible"]:
            row.update(effective_work_periods=[], effective_non_working_periods=[], is_effective=False)
            continue
        if inbound and kind in {"DAY_SWAP","TIME_SWAP","SHIFT_SWAP","TIME_CHANGE","OFF_DAY_SWAP"}:
            prefix = "from" if kind == "OFF_DAY_SWAP" else "to"
            working, remaining_work = claim(remaining_work,dt(row[prefix+"_start_at"]),dt(row[prefix+"_end_at"]))
        if (source and kind in {"LEAVE","DAY_SWAP","TIME_SWAP","SHIFT_SWAP","TIME_CHANGE"}) or (target and kind == "OFF_DAY_SWAP"):
            prefix = "to" if kind == "OFF_DAY_SWAP" else "from"
            nonworking, remaining_removed = claim(remaining_removed,dt(row[prefix+"_start_at"]),dt(row[prefix+"_end_at"]))
        row["effective_work_periods"] = serialize(working)
        row["effective_non_working_periods"] = serialize(nonworking)
        row["is_effective"] = bool(working or nonworking or kind.startswith("OT_"))
    # A remaining partial leave displays its retained working time.
    for row in reversed(details):
        if row["effective_non_working_periods"] and row["adjustment_type"] in {"LEAVE","DAY_SWAP","TIME_SWAP","SHIFT_SWAP","OFF_DAY_SWAP"}:
            row["effective_work_periods"] += serialize(remaining_work)
            break
    half_options = {}
    if shift and shift["work_period"] == "FULL":
        suffix = "-FULL-" + shift["version"]
        if shift["group_shift_code"].endswith(suffix):
            for period in ("HALF_FIRST","HALF_SECOND"):
                half_code = shift["group_shift_code"][:-len(suffix)]+"-"+period.replace("_","-")+"-"+shift["version"]
                half = db.execute(select(shifts).where(shifts.c.group_shift_code==half_code)).mappings().first()
                if half and half["work_period"]==period and half["duration_type"]==shift["duration_type"]:
                    try:
                        a,b=shift_interval(db,half,work_date)
                        if any(x<=a<b<=y for x,y in base_work):
                            half_options[period]={"start_at":a.isoformat(),"end_at":b.isoformat()}
                    except HTTPException:
                        pass

    duration = int(shift["duration_type"]) if shift else (48 if any(b.date()>work_date for a,b in work+overtime) else 24)
    boundary = datetime.combine(work_date,time.min)
    cutoff = boundary + timedelta(hours=duration)
    if any(a < boundary or b > cutoff for a,b in work+overtime):
        raise HTTPException(409, "Work or fixed OT exceeds the calendar attendance period")
    def intervals(values):
        return [{"start_at":a.isoformat(), "end_at":b.isoformat()} for a,b in values]
    return {
        "employee_code": employee_code, "work_date": work_date.isoformat(),
        "assignment_code": assignment["assignment_code"],
        "employee_group_code": group["employee_group_code"],
        "calendar_item_code": code, "group_shift_code": item["group_shift_code"],
        "duration_type": duration,
        "attendance_duration_type": int(shift["duration_type"]) if shift else 24,
        "shift_name": shift["shift_name"] if shift else None,
        "base_day_type": item["day_type"],
        "day_type": "WORK" if work or overtime else (
            item["day_type"] if not applicable else "OFF"),
        "work_periods": intervals(work), "overtime_periods": intervals(overtime),
        "base_work_periods": intervals(base_work), "base_overtime_periods": intervals(base_overtime),
        "base_ot_type": "FLEXIBLE" if base_flexible else ("FIXED" if base_overtime else "NONE"),
        "non_working_periods": intervals(removed), "adjustments": details,
        "employee_group_name": group["employee_group_name"], "half_options": half_options,
        "ot_type": ot_type,
        "ot_duration": sum(int((b-a).total_seconds()//60) for a,b in overtime) if ot_type == "FIXED" else None,
        "flexible_ot_start_at": (base_work if independent_leave else work)[-1][1].isoformat() if ot_type == "FLEXIBLE" else None,
        "independent_leave": independent_leave,
        "leave_create_allowed": team_adjustment_allowed,
        "leave_hr_create_allowed": not base_only,
        "adjustment_create_allowed": team_adjustment_allowed,
        "adjustment_hr_create_allowed": not base_only,
        "personal_adjustments_record_only": True,
        "attendance_work_periods": intervals(base_work),
        "attendance_overtime_periods": intervals(base_overtime),
        "attendance_ot_type": "FLEXIBLE" if base_flexible else ("FIXED" if base_overtime else "NONE"),
        "applied_adjustment_codes": [r["adjustment_code"] for r in applicable],
        "attendance_adjustment_codes": [],
        "adjustment_codes": [r["adjustment_code"] for r in changes],
        "source": "ADJUSTMENT" if applicable else "CALENDAR",
        "attendance_rules_configured": False,
    }


def check_cross_day_overlap(first, second):
    if not first or not second:
        return
    if first["employee_code"] != second["employee_code"]:
        return
    intervals = lambda row: [(dt(p["start_at"]),dt(p["end_at"])) for p in row["work_periods"]+row["overtime_periods"]]
    if any(a<d and c<b for a,b in intervals(first) for c,d in intervals(second)):
        raise HTTPException(409,"Overlapping work or fixed OT on adjacent calendar dates")


def resolve_schedule(db, employee_code: str, work_date: date):
    current = _resolve_schedule(db, employee_code, work_date)
    if current and (current["work_periods"] or current["overtime_periods"]):
        for offset in (-1,1):
            neighbor = _resolve_schedule(db,employee_code,work_date+timedelta(days=offset))
            check_cross_day_overlap(current,neighbor)
    return current



def resolve_attendance_schedule(db, employee_code: str, work_date: date):
    """Master-only punch plan, including adjacent-date checks.

    Even invalid or conflicting personal records cannot prevent a master
    authorized check-in/readiness request from resolving.
    """
    current = _resolve_schedule(db,employee_code,work_date,base_only=True)
    if current and current["work_periods"]:
        for offset in (-1,1):
            neighbor = _resolve_schedule(db,employee_code,work_date+timedelta(days=offset),base_only=True)
            check_cross_day_overlap(current,neighbor)
    return current
