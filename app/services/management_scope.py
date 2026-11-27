"""Position and organization visibility for management reads.

Action permissions remain in Policy & Authority; this module only determines
which employees appear in management views.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.employees import Employees
from app.models.positions import Position
from app.models.roles import Role

ScopeKind = Literal["ALL", "FIELD", "DEPARTMENT", "DIVISION"]
HR_ADMIN_ROLES = {"hr", "admin", "super admin"}


@dataclass(frozen=True)
class ManagementScope:
    kind: ScopeKind
    level: int = 0
    field_id: int | None = None
    department_id: int | None = None
    division_id: int | None = None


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
    kind = position.management_scope
    field_id = _valid_id(actor.field_id)
    department_id = _valid_id(actor.department_id)
    division_id = _valid_id(actor.division_id)
    if not field_id or kind not in {"FIELD", "DEPARTMENT", "DIVISION"}:
        return None
    if kind in {"DEPARTMENT", "DIVISION"} and not department_id:
        return None
    if kind == "DIVISION" and not division_id:
        return None
    return ManagementScope(kind, position.position_level, field_id, department_id, division_id)


def visible_management_employee_codes(db: Session, actor: Employees, *, team_only: bool = False) -> list[str]:
    scope = resolve_management_scope(db, actor, team_only=team_only)
    if scope is None:
        return []
    query = select(Employees.employee_code).where(Employees.is_active.is_(True))
    if scope.kind != "ALL":
        query = query.join(Position, Position.position_id == Employees.position_id).where(
            Position.is_active.is_(True),
            Position.position_level < scope.level,
            Employees.employee_code != actor.employee_code,
            Employees.field_id == scope.field_id,
        )
        if scope.kind in {"DEPARTMENT", "DIVISION"}:
            query = query.where(Employees.department_id == scope.department_id)
        if scope.kind == "DIVISION":
            query = query.where(Employees.division_id == scope.division_id)
    return list(db.scalars(query.order_by(Employees.employee_code)))


def can_manage_employee(db: Session, actor: Employees, target: Employees, *, team_only: bool = False) -> bool:
    return target.employee_code in visible_management_employee_codes(db, actor, team_only=team_only)
