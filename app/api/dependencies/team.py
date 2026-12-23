"""TEAM authorization rules and endpoint guards."""
from __future__ import annotations
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from .employee import get_current_employee
from .common.decorator_support import optional_decorator

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, func, select

from app.models.positions import Position
from app.models.roles import Role
from app.models.fields import Field
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.rbac import RbacCapabilityGroup, RbacPositionMapping

ScopeKind = Literal["ALL", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE"]
HR_ADMIN_ROLES = {"admin", "super admin"}
TEAM_SCOPE_BY_GROUP: dict[str, ScopeKind] = {
    "EXECUTIVE": "FIELD",
    "REGIONAL_DIRECTOR": "DEPARTMENT",
    "DISTRICT_MANAGER": "DIVISION",
}


@dataclass
class ManagementScope:
    kind: ScopeKind
    level: int = 0
    field_id: int | None = None
    department_id: int | None = None
    division_id: int | None = None
    route_id: int | None = None


def _valid_id(value: object) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def mapped_team_scope(db: Session, position_id: int | None) -> ScopeKind | None:
    if position_id is None:
        return None
    position = db.get(Position, position_id)
    if not position or not position.is_active:
        return None

    # The current PRMS mapping grants a scope only when it resolves to exactly
    # one supported capability group. Missing or ambiguous mappings deny access.
    mapping = RbacPositionMapping
    group = RbacCapabilityGroup
    groups = db.scalars(
        select(mapping.group_key)
        .join(group, and_(
            group.consumer_key == mapping.consumer_key,
            group.group_key == mapping.group_key,
            group.semantic_version == mapping.semantic_version,
        ))
        .where(
            mapping.consumer_key == "PRMS",
            mapping.position_id == position_id,
            mapping.semantic_version == 1,
            mapping.state == 1,
            mapping.ended_at.is_(None),
            mapping.effective_at <= func.current_timestamp(),
        )
        .limit(2)
    ).all()
    if len(groups) != 1:
        return None
    group_key = groups[0]
    if isinstance(group_key, bytes):
        group_key = group_key.decode("utf-8")
    return TEAM_SCOPE_BY_GROUP.get(group_key)


def resolve_management_scope(db: Session, actor: Employees, *, team_only: bool = False) -> ManagementScope | None:
    if actor.is_active not in (True, 1):
        return None
    role = db.get(Role, actor.role_id)
    if not team_only and role and role.role_name.strip().lower() in HR_ADMIN_ROLES:
        return ManagementScope("ALL")

    kind = mapped_team_scope(db, actor.position_id)
    if kind is None:
        return None

    field_id = _valid_id(actor.field_id)
    department_id = _valid_id(actor.department_id)
    division_id = _valid_id(actor.division_id)
    if not field_id:
        return None
    field = db.get(Field, field_id)
    if not field or not field.is_active:
        return None
    if kind in {"DEPARTMENT", "DIVISION"}:
        department = db.get(Department, department_id) if department_id else None
        if not department or not department.is_active or department.field_id != field_id:
            return None
    if kind == "DIVISION":
        division = db.get(Divisions, division_id) if division_id else None
        if not division or not division.is_active or division.field_id != field_id or division.department_id != department_id:
            return None
    return ManagementScope(kind, 0, field_id, department_id, division_id)


def management_employee_filter(scope: ManagementScope):
    """Employees in the authorized organization subtree."""
    field = Employees.field_id == scope.field_id
    if scope.kind == "FIELD":
        return field
    department = Employees.department_id == scope.department_id
    if scope.kind == "DEPARTMENT":
        return and_(field, department)
    division = Employees.division_id == scope.division_id
    if scope.kind == "DIVISION":
        return and_(field, department, division)
    return and_(field, department, division, Employees.routes_id == scope.route_id)


def visible_management_employee_codes(db: Session, actor: Employees, *, team_only: bool = False, include_peers: bool = False, include_inactive: bool = False) -> list[str]:
    """Return employees in the authorized scope for scoped attendance CRUD.

    include_peers is retained for compatibility. Inactive records are only
    included when explicitly requested for historical authorization.
    """
    scope = resolve_management_scope(db, actor, team_only=team_only)
    if scope is None:
        return []
    query = select(Employees.employee_code)
    if not include_inactive:
        query = query.where(Employees.is_active.is_(True))
    if scope.kind != "ALL":
        query = query.where(management_employee_filter(scope))
    return list(db.scalars(query.order_by(Employees.employee_code)))


def can_manage_employee(db: Session, actor: Employees, target: Employees, *, team_only: bool = False) -> bool:
    return target.employee_code in visible_management_employee_codes(db, actor, team_only=team_only)

def require_team_scope(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    if resolve_management_scope(db, actor, team_only=True) is None:
        raise HTTPException(status_code=403, detail=messages.MANAGEMENT_SCOPE_REQUIRED)
    return actor


def team_required(func=None, *, parameter=None):
    return optional_decorator(require_team_scope, func, parameter=parameter)


def resolve_workspace_scope(db: Session, actor: Employees, *, team_only: bool = False) -> ManagementScope | None:
    """Report/workspace scope: HR is company-wide; Team always uses position scope."""
    if actor is None or not actor.is_active:
        return None
    from .hr import can_manage_hr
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


