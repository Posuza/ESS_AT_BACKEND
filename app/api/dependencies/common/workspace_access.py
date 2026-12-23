"""Shared management scope and request mode validation."""
from __future__ import annotations

from typing import Literal
from fastapi import Depends, HTTPException, Query
from app.core import get_db
from ..employee import get_current_employee
from ..admin import is_admin
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.employees import Employees
from ..team import ManagementScope, resolve_management_scope, management_employee_filter
from ..hr import can_manage_hr


def resolve_workspace_scope(db: Session, actor: Employees, *, team_only: bool = False) -> ManagementScope | None:
    """Report/workspace scope: HR is company-wide; Team always uses position scope."""
    if actor is None or not actor.is_active:
        return None
    if not team_only and can_manage_hr(db, actor):
        return ManagementScope("ALL")
    return resolve_management_scope(db, actor, team_only=True)


def visible_workspace_employee_codes(db: Session, actor: Employees, *, team_only: bool = False, include_peers: bool = False, include_inactive: bool = False) -> list[str]:
    scope = resolve_workspace_scope(db, actor, team_only=team_only)
    if scope is None:
        return []
    query = select(Employees.employee_code)
    if not include_inactive:
        query = query.where(Employees.is_active.is_(True))
    if scope.kind != "ALL":
        query = query.where(management_employee_filter(scope))
    return list(db.scalars(query.order_by(Employees.employee_code)))


def can_manage_workspace_employee(db: Session, actor: Employees, target: Employees, *, team_only: bool = False) -> bool:
    return target.employee_code in visible_workspace_employee_codes(db, actor, team_only=team_only)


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
    management_mode: ManagementMode | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
):
    if management_mode is not None and resolve_selected_scope(db, actor, management_mode) is None:
        raise HTTPException(403, "Management permission required")
    return management_mode


def location_management_mode(
    management_mode: ManagementMode | None = Depends(validated_location_mode),
    db: Session = Depends(get_db),
):
    # Transitional state for assignment endpoints only.
    previous = db.info.get("location_management_mode")
    db.info["location_management_mode"] = management_mode
    try:
        yield management_mode
    finally:
        if previous is None:
            db.info.pop("location_management_mode", None)
        else:
            db.info["location_management_mode"] = previous
