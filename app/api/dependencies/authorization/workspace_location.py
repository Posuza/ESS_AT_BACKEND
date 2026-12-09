"""Explicit management mode for shared location endpoints.

The mode is a request selector, never a permission grant.
"""
from typing import Literal
from fastapi import Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.core import get_db
from ..authentication.employee import get_current_employee
from ..simple_authorize import can_manage_hr
from .management_scope import resolve_management_scope
from app.models.employees import Employees


def location_management_mode(
    management_mode: Literal["hr", "team"] | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
):
    if management_mode == "hr" and not can_manage_hr(db, actor):
        raise HTTPException(403, "HR management required")
    if management_mode == "team" and resolve_management_scope(db, actor, team_only=True) is None:
        raise HTTPException(403, "Team management required")
    # Session is request-local; restore even after a failed write.
    previous = db.info.get("location_management_mode")
    db.info["location_management_mode"] = management_mode
    try:
        yield
    finally:
        if previous is None:
            db.info.pop("location_management_mode", None)
        else:
            db.info["location_management_mode"] = previous
