"""Resolve immutable canonical codes; no integer fallback."""
import re
from fastapi import HTTPException
from sqlalchemy import select, Table, MetaData

ENTITIES = {
    "shift": ("at_shift", "shift_code", "sh"),
    "shift_template": ("at_shift_template", "shift_template_code", "sht"),
    "schedule": ("at_schedule", "schedule_code", "sch"),
    "schedule_template": ("at_schedule_template", "schedule_template_code", "scht"),
}

def resolve_code(db, entity, value):
    table, column, prefix = ENTITIES[entity]
    if not isinstance(value, str) or not re.fullmatch(prefix + r"[0-9]{6,}", value):
        raise HTTPException(422, "Invalid scheduling code")
    t=Table(table,MetaData(),autoload_with=db.connection())
    result=db.execute(select(t.c[column]).where(t.c[column]==value)).scalar_one_or_none()
    if result is None:
        raise HTTPException(404, "Scheduling code not found")
    return result


def resolve_day_item(db, employee_code, work_date, reference):
    if not isinstance(reference, str) or not re.fullmatch(r"D[A-Za-z0-9]+[0-9]{8}-[1-9][0-9]*", reference):
        raise HTTPException(422, "Invalid schedule day item code")
    if work_date is None:
        raise HTTPException(422, "work_date is required with a schedule day item")
    t=Table('at_emp_shift',MetaData(),autoload_with=db.connection())
    result=db.execute(select(t.c.emp_shift_code).where(t.c.emp_shift_code==reference,t.c.employee_code==employee_code,t.c.work_date==work_date,t.c.status=='ACTIVE')).scalar_one_or_none()
    if result is None:
        raise HTTPException(409, "Published session is no longer available for this employee/date")
    return result
