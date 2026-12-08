"""Position and organization visibility for management reads.

Action permissions remain in Policy & Authority; this module only determines
which employees appear in management views.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.employees import Employees
from app.models.positions import Position
from app.models.roles import Role

ScopeKind = Literal["ALL", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE"]
HR_ADMIN_ROLES = {"hr", "admin", "super admin"}


def can_view_hr_workspace(db: Session, actor: Employees) -> bool:
    """Allow HR/admin and managers whose organization contains the HR division."""
    if actor.is_active not in (True, 1):
        return False
    role = db.get(Role, actor.role_id)
    if role and role.role_name.strip().lower() in HR_ADMIN_ROLES:
        return True
    scope = resolve_management_scope(db, actor, team_only=True)
    if scope is None:
        return False
    hr_divisions = list(db.execute(
        select(Employees.field_id, Employees.department_id, Employees.division_id, Employees.routes_id)
        .join(Role, Role.role_id == Employees.role_id)
        .where(Role.role_name == "HR", Employees.is_active.is_(True), Employees.division_id.is_not(None))
        .distinct()
    ))
    return any(
        (scope.kind == "FIELD" and scope.field_id == field_id)
        or (scope.kind == "DEPARTMENT" and scope.field_id == field_id and scope.department_id == department_id)
        or (scope.kind == "DIVISION" and scope.field_id == field_id and scope.department_id == department_id and scope.division_id == division_id)
        or (scope.kind == "ROUTE" and scope.field_id == field_id and scope.department_id == department_id and scope.division_id == division_id and scope.route_id == route_id)
        for field_id, department_id, division_id, route_id in hr_divisions
    )


@dataclass(frozen=True)
class ManagementScope:
    kind: ScopeKind
    level: int = 0
    field_id: int | None = None
    department_id: int | None = None
    division_id: int | None = None
    route_id: int | None = None


def _valid_id(value: object) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def resolve_management_scope(db: Session, actor: Employees, *, team_only: bool = False) -> ManagementScope | None:
    if actor.is_active not in (True, 1):
        return None
    role = db.get(Role, actor.role_id)
    if not team_only and role and role.role_name.strip().lower() in HR_ADMIN_ROLES:
        return ManagementScope("ALL")

    if actor.position_id is None:
        return None
    position = db.get(Position, actor.position_id)
    if not position or not position.is_active or not position.is_management or position.position_level <= 0:
        return None
    # A position must explicitly permit management. Its configured scope is
    # an upper bound, never a reason to ignore a more specific assignment.
    configured = position.management_scope
    if configured not in {"FIELD", "DEPARTMENT", "DIVISION", "ROUTE"}:
        return None
    field_id = _valid_id(actor.field_id)
    department_id = _valid_id(actor.department_id)
    division_id = _valid_id(actor.division_id)
    route_id = _valid_id(actor.routes_id)
    if not field_id or (division_id and not department_id) or (route_id and not division_id):
        return None
    kind: ScopeKind = ("ROUTE" if route_id else "DIVISION" if division_id else
                       "DEPARTMENT" if department_id else "FIELD")
    depth = {"FIELD": 1, "DEPARTMENT": 2, "DIVISION": 3, "ROUTE": 4}
    if depth[kind] < depth[configured]:
        return None
    return ManagementScope(kind, position.position_level, field_id, department_id, division_id, route_id)


def visible_management_employee_codes(db: Session, actor: Employees, *, team_only: bool = False, include_peers: bool = False) -> list[str]:
    """Default to subordinate write scope plus self; opt in to wider organizational reads only."""
    scope = resolve_management_scope(db, actor, team_only=team_only)
    if scope is None:
        return []
    query = select(Employees.employee_code).where(Employees.is_active.is_(True))
    if scope.kind != "ALL":
        query = query.where(Employees.field_id == scope.field_id)
        if not include_peers:
            query = query.outerjoin(Position, Position.position_id == Employees.position_id).where(
                or_(Employees.employee_code == actor.employee_code,
                    (Position.is_active.is_(True) & (Position.position_level < scope.level)))
            )
        if scope.kind in {"DEPARTMENT", "DIVISION", "ROUTE"}:
            query = query.where(Employees.department_id == scope.department_id)
        if scope.kind in {"DIVISION", "ROUTE"}:
            query = query.where(Employees.division_id == scope.division_id)
        if scope.kind == "ROUTE":
            query = query.where(Employees.routes_id == scope.route_id)
    return list(db.scalars(query.order_by(Employees.employee_code)))


def can_manage_employee(db: Session, actor: Employees, target: Employees, *, team_only: bool = False) -> bool:
    return target.employee_code in visible_management_employee_codes(db, actor, team_only=team_only)
