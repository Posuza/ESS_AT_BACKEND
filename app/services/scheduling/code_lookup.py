"""Resolve immutable canonical codes; no integer fallback."""
import re
from app.core.attendance_session_code import GROUP_SESSION_CODE_PATTERN
from fastapi import HTTPException
def resolve_day_item(db, employee_code, work_date, reference):
    from .attendance_schedule import published_plans
    if not isinstance(reference,str) or not re.fullmatch(GROUP_SESSION_CODE_PATTERN,reference):
        raise HTTPException(422,"Invalid group schedule session code")
    if work_date is None:
        raise HTTPException(422,"work_date is required")
    if not published_plans(db,employee_code,work_date,session_id=reference):
        raise HTTPException(409,"Schedule session is unavailable")
    return reference
