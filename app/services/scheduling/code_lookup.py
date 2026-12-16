"""Resolve immutable canonical codes; no integer fallback."""
import re
from fastapi import HTTPException
def resolve_day_item(db, employee_code, work_date, reference):
    from .attendance_schedule import published_plans
    if not isinstance(reference,str) or not re.fullmatch(r"GS[0-9a-f]{48}",reference):
        raise HTTPException(422,"Invalid group schedule session code")
    if work_date is None:
        raise HTTPException(422,"work_date is required")
    if not published_plans(db,employee_code,work_date,session_id=reference):
        raise HTTPException(409,"Schedule session is unavailable")
    return reference
