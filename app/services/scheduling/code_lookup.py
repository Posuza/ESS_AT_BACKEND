"""Resolve immutable canonical codes; no integer fallback."""
import re
from fastapi import HTTPException
from sqlalchemy import text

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
    result = db.execute(text(f"SELECT {column} FROM {table} WHERE {column}=:key"), {"key": value}).scalar_one_or_none()
    if result is None:
        raise HTTPException(404, "Scheduling code not found")
    return result


def resolve_day_item(db, employee_code, work_date, reference):
    if not isinstance(reference, str) or not re.fullmatch(r"D[A-Za-z0-9]+[0-9]{8}-[1-9][0-9]*", reference):
        raise HTTPException(422, "Invalid schedule day item code")
    if work_date is None:
        raise HTTPException(422, "work_date is required with a schedule day item")
    result = db.execute(text("SELECT day_item_code FROM at_schedule_day_item WHERE day_item_code=:key AND employee_code=:employee AND work_date=:day AND is_current=1 AND status='PUBLISHED'"), {"key": reference, "employee": employee_code, "day": work_date.isoformat()}).scalar_one_or_none()
    if result is None:
        raise HTTPException(409, "Published session is no longer available for this employee/date")
    return result
