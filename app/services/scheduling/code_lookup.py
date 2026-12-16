"""Resolve immutable canonical codes; no integer fallback."""
import re
from fastapi import HTTPException
from sqlalchemy import select
from app.core.table_registry import get_table

ENTITIES = {
    "shift_template": ("at_shift_template", "shift_template_code", "(?:st|sht)"),
    "schedule_template": ("at_schedule_template", "schedule_template_code", "(?:sct|scht)"),
}

def resolve_code(db, entity, value):
    if entity not in ENTITIES:
        raise HTTPException(422, 'Retired scheduling entity; use current template or employee shift codes')
    table, column, prefix = ENTITIES[entity]
    if not isinstance(value, str) or not re.fullmatch(prefix + r"[0-9]+", value):
        raise HTTPException(422, "Invalid scheduling code")
    t=get_table(db,table)
    result=db.execute(select(t.c[column]).where(t.c[column]==value)).scalar_one_or_none()
    if result is None:
        raise HTTPException(404, "Scheduling code not found")
    return result


def resolve_day_item(db, employee_code, work_date, reference):
    from .attendance_schedule import published_plans
    if not isinstance(reference,str) or not re.fullmatch(r"GS[0-9a-f]{48}",reference):
        raise HTTPException(422,"Invalid group schedule session code")
    if work_date is None:
        raise HTTPException(422,"work_date is required")
    if not published_plans(db,employee_code,work_date,session_id=reference):
        raise HTTPException(409,"Schedule session is unavailable")
    return reference
