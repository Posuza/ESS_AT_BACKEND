"""Atomic calendar, assignment and adjustment creation. No legacy table access."""
from datetime import datetime, time
from fastapi import HTTPException
from sqlalchemy import select, insert, update, or_
from app.core.table_registry import get_table
from app.core.code_sequences import writer_lock
from app.models.employees import Employees
from .group_configuration import now
from .schedule_resolver import resolve_schedule, dt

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

def calendar_create(db, payload, actor):
    writer_lock(db)
    t = get_table(db,"at_calendar_item")
    g = get_table(db,"at_employee_group")
    s = get_table(db,"at_group_shift")
    v = payload.model_dump()
    if not one(db,g,"employee_group_code",payload.employee_group_code)["is_active"]:
        raise HTTPException(409,"Inactive group")
    if db.execute(select(t.c.calendar_item_code).where(
        t.c.employee_group_code == payload.employee_group_code,
        t.c.work_date == payload.work_date)).first():
        raise HTTPException(409,"Calendar day already exists")
    if payload.group_shift_code:
        shift = one(db,s,"group_shift_code",payload.group_shift_code)
        if not shift["is_active"] or shift["work_period"] != payload.day_type.removeprefix("WORK_"):
            raise HTTPException(409,"Shift unavailable or period mismatch")
        if dt(shift["effective_at"]).date() > payload.work_date or (
            shift["terminated_at"] and dt(shift["terminated_at"]).date() <= payload.work_date):
            raise HTTPException(409,"Shift not effective")
        db.execute(update(s).where(s.c.group_shift_code == payload.group_shift_code).values(
            is_used=1,updated_by=actor,updated_at=now()))
    v["calendar_item_code"] = next_code(db,t,"calendar_item_code","CI")
    db.execute(insert(t).values(**v))
    db.commit()
    return v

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
    if payload.effective_at.date() < now().date():
        raise HTTPException(409,"Retroactive assignment changes are not supported")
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

def adjustment_create(db,payload,actor,allowed_employees=None):
    writer_lock(db)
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
        if day < now().date():
            raise HTTPException(409,"Retroactive adjustments are not supported")
        dates[code] = day
    for code,start,end in ((payload.from_calendar_item_code,payload.from_start_at,payload.from_end_at),
                           (payload.to_calendar_item_code,payload.to_start_at,payload.to_end_at)):
        if start and (start.date()!=dates[code] or (end-start).total_seconds()>86400):
            raise HTTPException(422,"Interval must start on referenced calendar date and span at most 24 hours")
    base = resolve_schedule(db,employee,dates[payload.from_calendar_item_code])
    if not base or base["assignment_code"] != payload.assignment_code:
        raise HTTPException(409,"Assignment cannot be resolved")
    if payload.from_start_at:
        periods = [(dt(p["start_at"]),dt(p["end_at"])) for p in base["work_periods"]]
        if not any(x<=payload.from_start_at and payload.from_end_at<=y for x,y in periods):
            raise HTTPException(409,"Source interval is not available")
        if payload.adjustment_type=="DAY_SWAP" and periods!=[(payload.from_start_at,payload.from_end_at)]:
            raise HTTPException(409,"Day swap must cover the full working interval")
    v = payload.model_dump()
    v.update(adjustment_code=next_code(db,t,"adjustment_code","ADJ"),
             is_used=0,created_by=actor,created_at=now())
    try:
        db.execute(insert(t).values(**v))
        # Resolve both dates before committing; overlap/errors roll back both.
        for day in set(dates.values()):
            resolve_schedule(db,employee,day)
        db.execute(update(a).where(a.c.assignment_code==payload.assignment_code).values(
            is_used=1,updated_by=actor,updated_at=now()))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return v
