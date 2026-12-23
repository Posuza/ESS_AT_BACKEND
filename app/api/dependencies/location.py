"""Location scope validation; no session authorization state."""
from __future__ import annotations
from typing import Literal
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from app.core import get_db
from app.models.employees import Employees
from .employee import get_current_employee
from .admin import is_admin
from .hr import can_manage_hr
from .team import ManagementScope, resolve_management_scope

ManagementMode = Literal["admin", "hr", "team"]


def resolve_selected_scope(db: Session, actor: Employees, mode: ManagementMode) -> ManagementScope | None:
    if actor is None or not actor.is_active:
        return None
    if mode == "admin":
        return ManagementScope("ALL") if is_admin(db, actor) else None
    if mode == "hr":
        return ManagementScope("ALL") if can_manage_hr(db, actor) else None
    if mode == "team":
        return resolve_management_scope(db, actor, team_only=True)
    return None


def validated_location_mode(
    request: Request,
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
):
    path = request.scope.get("route").path
    mode = next((area for area in ("admin", "hr", "team") if f"/{area}/locations/" in path), None)
    if mode is None:
        # Personal attendance may read site metadata, never manage it.
        if request.method == "GET" and "/site-locations" in path and "/management-permissions" not in path:
            return None
        raise HTTPException(403, "Explicit management location route required")
    if resolve_selected_scope(db, actor, mode) is None:
        raise HTTPException(403, "Management permission required")
    return mode

