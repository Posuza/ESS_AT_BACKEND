"""Atomic calendar, assignment and adjustment creation. No legacy table access."""
import json
from uuid import uuid4
from datetime import datetime, time, timedelta
from fastapi import HTTPException
from sqlalchemy import select, insert, update, delete, or_, Integer
from app.core.table_registry import get_table
from app.core.code_sequences import writer_lock
from app.models.employees import Employees
from .group_configuration import now
from .leave_records import independent_leave_day, linked_adjustments, schedule_has_checkout
# DEV_SIMULATION: REMOVE BEFORE PRODUCTION
from app.core.clock import business_now, business_today
from .schedule_resolver import (resolve_schedule, dt, adjustment_fits_master, _resolve_schedule,
                                adjustment_is_unstarted, schedule_has_history)

def one(db, table, key, value):
    row = db.execute(select(table).where(table.c[key] == value)).mappings().first()
    if row is None:
        raise HTTPException(404, f"Unknown {key}")
    return row

def next_code(db, table, key, prefix):
    values = db.scalars(select(table.c[key]))
    n = max((int(v[len(prefix):]) for v in values if isinstance(v,str)
             and v.startswith(prefix) and v[len(prefix):].isascii()
             and v[len(prefix):].isdigit()), default=0)
    return f"{prefix}{n+1}"

def ensure_schedule_unused(db, employee, *, days=None, from_date=None):
    """Protect recorded schedule identity even when an old adjustment has no usage flag."""
    if schedule_has_history(db, employee, days=days, from_date=from_date):
        raise HTTPException(409, "Schedule has attendance or readiness history; use a future date")


def calendar_members(db, group_code, day):
    a = get_table(db, "at_employee_group_assignment")
    stamp = datetime.combine(day, time.min)
    return set(db.scalars(select(a.c.employee_code).where(
        a.c.employee_group_code == group_code,
        a.c.is_active == 1,
        a.c.effective_at <= stamp,
        or_(a.c.terminated_at.is_(None), a.c.terminated_at > stamp)
    )))


def calendar_guard(db, payload, *, existing=None):
    # ORIGINAL: if payload.work_date < now().date():
    # DEV_SIMULATION: REMOVE BEFORE PRODUCTION
    if payload.work_date < business_today():
        raise HTTPException(409, "Past calendar dates are immutable")
    # ORIGINAL: if existing is not None and payload.work_date <= now().date():
    # DEV_SIMULATION: REMOVE BEFORE PRODUCTION
    if existing is not None and payload.work_date <= business_today():
        raise HTTPException(409, "Only future calendar dates may be edited")
    g = get_table(db, "at_employee_group")
    s = get_table(db, "at_group_shift")
    if not one(db,g,"employee_group_code",payload.employee_group_code)["is_active"]:
        raise HTTPException(409,"Inactive group")
    if existing is not None:
        adj = get_table(db,"at_emp_shift_adjustment")
        code = existing["calendar_item_code"]
        if db.execute(select(adj.c.adjustment_code).where(or_(
            adj.c.from_calendar_item_code == code,
            adj.c.to_calendar_item_code == code),
            adj.c.adjustment_type != "LEAVE").limit(1)).first():
            raise HTTPException(409,"Calendar date has dependent swap or OT adjustments")
    members = calendar_members(db,payload.employee_group_code,payload.work_date)
    for employee in members:
        ensure_schedule_unused(db,employee,days={payload.work_date})
    if payload.group_shift_code:
        shift = one(db,s,"group_shift_code",payload.group_shift_code)
        if not shift["is_active"] or shift["work_period"] != payload.day_type.removeprefix("WORK_"):
            raise HTTPException(409,"Shift unavailable or period mismatch")
        if dt(shift["effective_at"]).date() > payload.work_date or (
            shift["terminated_at"] and dt(shift["terminated_at"]).date() <= payload.work_date):
            raise HTTPException(409,"Shift not effective")
    return members


def mark_calendar_shift(db, code, actor):
    if code:
        s = get_table(db,"at_group_shift")
        db.execute(update(s).where(s.c.group_shift_code == code).values(
            is_used=1,updated_by=actor,updated_at=now()))


def calendar_bulk_create(db, items, actor):
    """All-or-nothing creation. Existing dates are never overwritten."""
    writer_lock(db)
    t = get_table(db,"at_calendar_item")
    created, affected = [], set()
    try:
        for payload in items:
            members = calendar_guard(db,payload)
            if db.execute(select(t.c.calendar_item_code).where(
                t.c.employee_group_code == payload.employee_group_code,
                t.c.work_date == payload.work_date)).first():
                raise HTTPException(409,f"Calendar day already exists: {payload.work_date}")
            v = payload.model_dump()
            v["calendar_item_code"] = next_code(db,t,"calendar_item_code","CI")
            db.execute(insert(t).values(**v))
            mark_calendar_shift(db,payload.group_shift_code,actor)
            affected.update((employee,payload.work_date) for employee in members)
            created.append(v)
        # Validate after staging the complete batch, including adjacent days.
        for employee,day in sorted(affected):
            resolve_schedule(db,employee,day)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return created


def calendar_create(db, payload, actor):
    return calendar_bulk_create(db,[payload],actor)[0]


def calendar_update(db, code, payload, actor):
    writer_lock(db)
    t = get_table(db,"at_calendar_item")
    try:
        old = one(db,t,"calendar_item_code",code)
        expected = payload.expected.model_dump()
        if any(old[key] != value for key,value in expected.items()):
            raise HTTPException(409,"Calendar changed. Reload before editing.")
        if old["employee_group_code"] != payload.employee_group_code or old["work_date"] != payload.work_date:
            raise HTTPException(422,"Calendar group and date cannot change")
        members = calendar_guard(db,payload,existing=old)
        values = payload.model_dump(exclude={"expected"})
        db.execute(update(t).where(t.c.calendar_item_code==code).values(**values))
        mark_calendar_shift(db,payload.group_shift_code,actor)
        for employee in sorted(members):
            resolve_schedule(db,employee,payload.work_date)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {**values,"calendar_item_code":code}


def assignment_create(db,payload,actor):
    writer_lock(db)
    a = get_table(db,"at_employee_group_assignment")
    g = get_table(db,"at_employee_group")
    c = get_table(db,"at_calendar_item")
    adj = get_table(db,"at_emp_shift_adjustment")
    employee = db.get(Employees,payload.employee_code)
    if not employee or not employee.is_active:
        raise HTTPException(404,"Active employee not found")
    if not one(db,g,"employee_group_code",payload.employee_group_code)["is_active"]:
        raise HTTPException(409,"Inactive group")
    # ORIGINAL: if payload.effective_at.date() < now().date():
    # DEV_SIMULATION: REMOVE BEFORE PRODUCTION
    if payload.effective_at.date() < business_today():
        raise HTTPException(409,"Retroactive assignment changes are not supported")
    ensure_schedule_unused(db,payload.employee_code,from_date=payload.effective_at.date())
    rows = db.execute(select(a).where(a.c.employee_code == payload.employee_code)).mappings().all()
    if any(dt(r["effective_at"]) >= payload.effective_at for r in rows):
        raise HTTPException(409,"Assignment must follow existing versions")
    active = [r for r in rows if r["is_active"] and (not r["terminated_at"] or dt(r["terminated_at"]) > payload.effective_at)]
    if len(active)>1:
        raise HTTPException(409,"Overlapping assignments")
    if active:
        old = active[0]
        # Do not strand adjustments on or after the replacement date.
        future = db.execute(select(adj.c.adjustment_code).join(c,or_(
            c.c.calendar_item_code==adj.c.from_calendar_item_code,
            c.c.calendar_item_code==adj.c.to_calendar_item_code)).where(
            adj.c.assignment_code==old["assignment_code"],
            c.c.work_date>=payload.effective_at.date()).limit(1)).first()
        if future:
            raise HTTPException(409,"Existing adjustments must be resolved before reassignment")
        db.execute(update(a).where(a.c.assignment_code==old["assignment_code"]).values(
            terminated_at=payload.effective_at,updated_by=actor,updated_at=now()))
    versions = [int(r["version"][1:]) for r in rows if str(r["version"]).startswith("V") and str(r["version"])[1:].isdigit()]
    v = payload.model_dump()
    v.update(assignment_code=next_code(db,a,"assignment_code","EGA"),
             version=f"V{max(versions,default=0)+1}",is_used=0,is_active=1,
             created_by=actor,created_at=now())
    db.execute(insert(a).values(**v))
    db.commit()
    return v

def validate_adjustment(db,payload,allowed_employees=None,*,hr_correction=False):
    writer_lock(db)
    # Same minute precision as the time picker; authoritative Bangkok clock
    # also honors development time simulation.
    current_minute = business_now().replace(second=0, microsecond=0)
    a = get_table(db,"at_employee_group_assignment")
    c = get_table(db,"at_calendar_item")
    t = get_table(db,"at_emp_shift_adjustment")
    assignment = one(db,a,"assignment_code",payload.assignment_code)
    employee = assignment["employee_code"]
    if allowed_employees is not None and employee not in allowed_employees:
        raise HTTPException(403,"Employee outside your team")
    dates = {}
    for code in {payload.from_calendar_item_code,payload.to_calendar_item_code}-{None}:
        item = one(db,c,"calendar_item_code",code)
        day = datetime.fromisoformat(str(item["work_date"])).date()
        stamp = datetime.combine(day,time.min)
        if item["employee_group_code"] != assignment["employee_group_code"] or not assignment["is_active"] or dt(assignment["effective_at"])>stamp or (assignment["terminated_at"] and dt(assignment["terminated_at"])<=stamp):
            raise HTTPException(409,"Calendar outside effective assignment")
        # ORIGINAL: if day < now().date():
        # DEV_SIMULATION: REMOVE BEFORE PRODUCTION
        dates[code] = day
    masters = {code: _resolve_schedule(db, employee, day, base_only=True) for code, day in dates.items()}
    if payload.adjustment_type == "LEAVE":
        code = payload.from_calendar_item_code
        day = dates[code]
        master = masters[code]
        rows = linked_adjustments(db,payload.assignment_code,code)
        if independent_leave_day(rows):
            if not master or master["assignment_code"] != payload.assignment_code:
                raise HTTPException(409,"Assignment cannot be resolved")
            if not hr_correction and (day < current_minute.date() or
                payload.from_start_at < current_minute or schedule_has_checkout(db,employee,day)):
                raise HTTPException(409,"Past or completed leave records require HR correction")
            a,b = payload.from_start_at,payload.from_end_at
            midnight = datetime.combine(day,time.min)
            if a < midnight or b > midnight+timedelta(hours=master["duration_type"]) or b-a > timedelta(hours=24):
                raise HTTPException(422,"Leave interval must fit the calendar attendance period")
            # Off days may store a record but never apply it. On working
            # dates, continue to constrain new leave to the master period.
            if master["base_day_type"].startswith("WORK_") and not adjustment_fits_master(payload.model_dump(),masters):
                raise HTTPException(409,"Leave must fit the current master working periods")
            if any(dt(r["from_start_at"]) < b and a < dt(r["from_end_at"]) for r in rows):
                raise HTTPException(409,"Leave overlaps an existing personal leave record")
            return employee, dates
    if any(day < current_minute.date() for day in dates.values()):
        raise HTTPException(409,"Retroactive adjustments are not supported")
    if not adjustment_fits_master(payload.model_dump(), masters):
        raise HTTPException(409, "Adjustment must fit the current master working periods")
    # Both sides of a timed adjustment must be prospective. This also covers
    # full/half-day presets and requests sent directly to the API.
    for start in (payload.from_start_at, payload.to_start_at):
        if start is not None and start < current_minute:
            raise HTTPException(409, "Adjustment start time cannot be in the past")
    ensure_schedule_unused(db,employee,days=set(dates.values()))
    for code,start,end in ((payload.from_calendar_item_code,payload.from_start_at,payload.from_end_at),
                           (payload.to_calendar_item_code,payload.to_start_at,payload.to_end_at)):
        if start:
            day = dates[code]
            resolved = resolve_schedule(db,employee,day)
            duration = resolved["duration_type"] if resolved else 24
            boundary = datetime.combine(day,time.min)
            # A swap may transfer overnight work to a previously unscheduled day off.
            if resolved and resolved["base_day_type"] in ("OFF","HOLIDAY"):
                duration = 48
            if start < boundary or end > boundary+timedelta(hours=duration) or (end-start).total_seconds()>86400:
                raise HTTPException(422,"Interval must fit the referenced calendar attendance period and span at most 24 hours")
    base = resolve_schedule(db,employee,dates[payload.from_calendar_item_code])
    if not base or base["assignment_code"] != payload.assignment_code:
        raise HTTPException(409,"Assignment cannot be resolved")
    if payload.adjustment_type in ("OT_CHANGE","OT_CANCEL") and payload.from_start_at is None and base["ot_type"] != "FLEXIBLE":
        raise HTTPException(409,"An existing flexible OT configuration is required")
    if payload.adjustment_type == "OFF_DAY_SWAP":
        # Both future dates are resolved; historical worked date is untouched.
        # Require a prior day swap (or its correction) that granted this day off.
        # ORIGINAL: if any(day <= now().date() for day in dates.values()):
        # DEV_SIMULATION: REMOVE BEFORE PRODUCTION
        if any(day <= current_minute.date() for day in dates.values()):
            raise HTTPException(409,"Off-day replacement requires two future dates")
        source = payload.from_calendar_item_code
        prior = db.execute(select(t).where(
            t.c.assignment_code == payload.assignment_code,
            or_(
                (t.c.adjustment_type == "DAY_SWAP") & (t.c.from_calendar_item_code == source),
                (t.c.adjustment_type == "OFF_DAY_SWAP") & (t.c.to_calendar_item_code == source),
            ))).mappings().all()
        if not prior or base["work_periods"] or base["ot_type"] != "NONE":
            raise HTTPException(409,"No remaining swapped day-off entitlement")
        # The reinstated interval must match a previous removal on that date.
        if not any(
            (dt(row["from_start_at"]),dt(row["from_end_at"])) == (payload.from_start_at,payload.from_end_at)
            if row["adjustment_type"]=="DAY_SWAP" else
            (dt(row["to_start_at"]),dt(row["to_end_at"])) == (payload.from_start_at,payload.from_end_at)
            for row in prior):
            raise HTTPException(409,"Restored work must match original swapped interval")
        target = resolve_schedule(db,employee,dates[payload.to_calendar_item_code])
        if not target or target["assignment_code"] != payload.assignment_code or target["ot_type"] != "NONE" or target["work_periods"] != [
            {"start_at":payload.to_start_at.isoformat(),"end_at":payload.to_end_at.isoformat()}]:
            raise HTTPException(409,"Replacement day must be a complete working day without OT")
    elif payload.from_start_at:
        key = "overtime_periods" if payload.adjustment_type in ("OT_CHANGE","OT_CANCEL") else "work_periods"
        periods = [(dt(p["start_at"]),dt(p["end_at"])) for p in base[key]]
        if not any(x<=payload.from_start_at and payload.from_end_at<=y for x,y in periods):
            raise HTTPException(409,"Source interval is not available")
        if payload.adjustment_type=="DAY_SWAP" and periods!=[(payload.from_start_at,payload.from_end_at)]:
            raise HTTPException(409,"Day swap must cover the full working interval")
    return employee, dates

def audit_schedule_snapshot(db, employee, days):
    snapshots = {}
    for day in sorted(set(days)):
        resolved = resolve_schedule(db, employee, day)
        if resolved is None:
            snapshots[day.isoformat()] = None
            continue
        state = dict(resolved)
        for key, periods_key in (("working_minutes", "work_periods"),
                                 ("non_working_minutes", "non_working_periods"),
                                 ("base_working_minutes", "base_work_periods"),
                                 ("overtime_minutes", "overtime_periods")):
            state[key] = sum(int((dt(p["end_at"]) - dt(p["start_at"])).total_seconds() // 60)
                             for p in state.get(periods_key, []))
        snapshots[day.isoformat()] = state
    return snapshots


def audit_adjustment_state(row, schedules):
    state = dict(row) if row is not None else {}
    if state:
        reason = str(state.get("reason") or "")
        if state.get("adjustment_type") == "LEAVE":
            leave_reason, separator, remark = reason.partition(" · ")
            state["leave_reason"] = leave_reason
            state["remark"] = remark if separator else ""
        else:
            state["remark"] = reason
    return {**state, "resolved_schedules": schedules}


def adjustment_create(db,payload,actor,allowed_employees=None,*,hr_correction=False):
    writer_lock(db)
    employee, dates = validate_adjustment(db,payload,allowed_employees,hr_correction=hr_correction)
    t = get_table(db,"at_emp_shift_adjustment")
    a = get_table(db,"at_employee_group_assignment")
    v = payload.model_dump()
    v.update(adjustment_code=next_adjustment_code(db,t),
             is_used=0,created_by=actor,created_at=now())
    try:
        original = audit_schedule_snapshot(db, employee, dates.values())
        db.execute(insert(t).values(**v))
        # Resolve both dates before committing; overlap/errors roll back both.
        for day in set(dates.values()):
            resolve_schedule(db,employee,day)
        db.execute(update(a).where(a.c.assignment_code==payload.assignment_code).values(
            is_used=1,updated_by=actor,updated_at=now()))
        adjustment_history(db, v["adjustment_code"], "CREATE", audit_adjustment_state(None, original), audit_adjustment_state(v, audit_schedule_snapshot(db, employee, dates.values())), actor, payload.reason)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return v


def next_adjustment_code(db,t):
    # Include deleted adjustment codes in allocation: history is immutable.
    h = get_table(db,"at_emp_shift_log")
    values = list(db.scalars(select(t.c.adjustment_code)))
    values += list(db.scalars(select(h.c.emp_shift_code).where(
        h.c.action.in_(("ADJUSTMENT_CREATE","ADJUSTMENT_CANCEL","ADJUSTMENT_UPDATE")))))
    n = max((int(v[3:]) for v in values if isinstance(v,str)
             and v.startswith("ADJ") and v[3:].isascii() and v[3:].isdigit()),default=0)
    return f"ADJ{n+1}"

def adjustment_history(db,code,action,before,after,actor,reason):
    h = get_table(db,"at_emp_shift_log")
    def encode(value):
        return json.dumps(dict(value),ensure_ascii=False,default=str,sort_keys=True) if value is not None else None
    # Rebuilt databases use explicit text keys; fresh deployments may use integer identity.
    key = {} if isinstance(h.c.emp_shift_log_code.type, Integer) else {"emp_shift_log_code": uuid4().hex}
    db.execute(insert(h).values(**key,emp_shift_code=code,action=f"ADJUSTMENT_{action}",
        before_data=encode(before),after_data=encode(after),change_reason=reason,
        changed_by=actor,changed_at=now()))

def adjustment_cancel(db,code,reason,actor,allowed_employees=None,*,hr_correction=False):
    writer_lock(db)
    t = get_table(db,"at_emp_shift_adjustment")
    a = get_table(db,"at_employee_group_assignment")
    c = get_table(db,"at_calendar_item")
    row = one(db,t,"adjustment_code",code)
    assignment = one(db,a,"assignment_code",row["assignment_code"])
    employee = assignment["employee_code"]
    if allowed_employees is not None and employee not in allowed_employees:
        raise HTTPException(403,"Employee outside your team")
    independent = row["adjustment_type"] == "LEAVE" and independent_leave_day(
        linked_adjustments(db,row["assignment_code"],row["from_calendar_item_code"]))
    if row["is_used"] and not independent:
        raise HTTPException(409,"Used adjustment cannot be cancelled")
    date_by_code = {}
    for key in {row["from_calendar_item_code"],row["to_calendar_item_code"]}-{None}:
        item = one(db,c,"calendar_item_code",key)
        date_by_code[key] = datetime.fromisoformat(str(item["work_date"])).date()
    dates = set(date_by_code.values())
    if not (independent and hr_correction) and not adjustment_is_unstarted(row, date_by_code, business_now()):
        raise HTTPException(409,"Only unstarted adjustments may be cancelled without HR correction")
    if independent:
        if not hr_correction and any(schedule_has_checkout(db,employee,day) for day in dates):
            raise HTTPException(409,"Completed attendance requires HR correction")
    else:
        ensure_schedule_unused(db,employee,days=dates)
    keys = {row["from_calendar_item_code"],row["to_calendar_item_code"]}-{None}
    siblings = db.execute(select(t).where(t.c.assignment_code==row["assignment_code"],
        t.c.adjustment_code!=code,
        or_(t.c.from_calendar_item_code.in_(keys),t.c.to_calendar_item_code.in_(keys)))).mappings().all()
    def order(item):
        key = str(item["adjustment_code"])
        return (str(item["created_at"] or ""),int(key[3:]) if key.startswith("ADJ") and key[3:].isdigit() else 0,key)
    if not independent and any(order(item)>order(row) for item in siblings):
        raise HTTPException(409,"Later adjustments depend on affected dates; cancel them first")
    try:
        original = audit_schedule_snapshot(db, employee, dates)
        criteria = [t.c.adjustment_code==code]
        if not independent:
            criteria.append(t.c.is_used==0)
        result = db.execute(delete(t).where(*criteria))
        if result.rowcount != 1:
            raise HTTPException(409,"Adjustment changed concurrently")
        for day in dates:
            resolved = resolve_schedule(db,employee,day)
            if not resolved or resolved["assignment_code"] != row["assignment_code"]:
                raise HTTPException(409,"Assignment cannot be resolved after cancellation")
        adjustment_history(db,code,"CANCEL",audit_adjustment_state(row, original),audit_adjustment_state(None, audit_schedule_snapshot(db, employee, dates)),actor,reason)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"adjustment_code":code,"cancelled":True}


def adjustment_update(db,code,payload,actor,allowed_employees=None,*,hr_correction=False):
    """Preserve audit history; allow independent leave corrections."""
    writer_lock(db)
    t = get_table(db,"at_emp_shift_adjustment")
    a = get_table(db,"at_employee_group_assignment")
    c = get_table(db,"at_calendar_item")
    old = dict(one(db,t,"adjustment_code",code))
    assignment = one(db,a,"assignment_code",old["assignment_code"])
    employee = assignment["employee_code"]
    if allowed_employees is not None and employee not in allowed_employees:
        raise HTTPException(403,"Employee outside your team")
    independent = old["adjustment_type"] == "LEAVE" and independent_leave_day(
        linked_adjustments(db,old["assignment_code"],old["from_calendar_item_code"]))
    if (old["adjustment_type"] == "LEAVE") != (payload.adjustment_type == "LEAVE"):
        raise HTTPException(422,"Cannot convert leave into a structural adjustment or vice versa")
    if independent and payload.from_calendar_item_code != old["from_calendar_item_code"]:
        raise HTTPException(422,"Keep the leave record on its original calendar date")
    if old["is_used"] and not independent:
        raise HTTPException(409,"Used adjustment cannot be edited; create a correction")
    if payload.assignment_code != old["assignment_code"]:
        raise HTTPException(422,"Cannot change adjustment assignment")
    # Preserve order: later adjustments can depend on this row. Restrict editing
    # to rows with no later adjustments touching any affected calendar date.
    keys = {old["from_calendar_item_code"],old["to_calendar_item_code"],
            payload.from_calendar_item_code,payload.to_calendar_item_code}-{None}
    date_by_code = {}
    for key in keys:
        item = one(db,c,"calendar_item_code",key)
        date_by_code[key] = datetime.fromisoformat(str(item["work_date"])).date()
    current_minute = business_now()
    if not (independent and hr_correction) and not adjustment_is_unstarted(old, date_by_code, current_minute):
        raise HTTPException(409,"Only unused adjustments whose intervals have not started may be edited")
    if not (independent and hr_correction) and not adjustment_is_unstarted(payload.model_dump(), date_by_code, current_minute):
        raise HTTPException(409,"Updated adjustment must start after the current business minute")
    days = set(date_by_code.values())
    if independent:
        if not hr_correction and any(schedule_has_checkout(db,employee,day) for day in days):
            raise HTTPException(409,"Completed attendance requires HR correction")
    else:
        ensure_schedule_unused(db,employee,days=days)
    siblings = db.execute(select(t).where(t.c.assignment_code==old["assignment_code"],
        t.c.adjustment_code!=code,
        or_(t.c.from_calendar_item_code.in_(keys),t.c.to_calendar_item_code.in_(keys)))).mappings().all()
    def order(row):
        key = str(row["adjustment_code"])
        return (str(row["created_at"] or ""),int(key[3:]) if key.startswith("ADJ") and key[3:].isdigit() else 0,key)
    if not independent and any(order(row)>order(old) for row in siblings):
        raise HTTPException(409,"Later adjustments depend on affected dates; create a correction")
    try:
        original = audit_schedule_snapshot(db, employee, days)
        # Transaction-local removal lets the common validator see the schedule
        # without the old adjustment. No intermediate state is committed.
        criteria = [t.c.adjustment_code==code]
        if not independent:
            criteria.append(t.c.is_used==0)
        result = db.execute(delete(t).where(*criteria))
        if result.rowcount != 1:
            raise HTTPException(409,"Adjustment changed concurrently")
        validate_adjustment(db,payload,allowed_employees,hr_correction=hr_correction and independent)
        values = {**old, **payload.model_dump(), "updated_by":actor,"updated_at":now()}
        if independent:
            # Only structural attendance adjustments need a usage lock.
            # The old flag remains in the immutable UPDATE before_data.
            values["is_used"] = 0
        db.execute(insert(t).values(**values))
        for day in days:
            resolved = resolve_schedule(db,employee,day)
            if not resolved or resolved["assignment_code"] != old["assignment_code"]:
                raise HTTPException(409,"Assignment cannot be resolved after edit")
        adjustment_history(db,code,"UPDATE",audit_adjustment_state(old, original),audit_adjustment_state({**old, **values}, audit_schedule_snapshot(db, employee, days)),actor,payload.reason)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return values

