"""Shared HR or Team visibility for reports and workspace reads."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.employees import Employees
from ..authorization.team import ManagementScope, resolve_management_scope, management_employee_filter
from ..authorization.hr import can_manage_hr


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
