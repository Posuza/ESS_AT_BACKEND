"""Position and organization visibility for management reads.

Action permissions remain in Policy & Authority; this module only determines
which employees appear in management views.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models.employees import Employees
from app.models.positions import Position
from app.models.roles import Role

ScopeKind = Literal["ALL", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE"]
HR_ADMIN_ROLES = {"hr", "admin", "super admin"}
TEAM_MANAGEMENT_POSITION_IDS = frozenset({1, 2, 3, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20})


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
    if scope.kind == "ALL":
        return True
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
    # Approved GUTS positions retain eligibility. Legacy NULL means AUTO;
    # explicit settings honor the administrator-controlled management flag.
    if not position or not position.is_active or position.position_id not in TEAM_MANAGEMENT_POSITION_IDS:
        return None
    configured = position.management_scope
    if configured == "NONE" or (configured is not None and not position.is_management):
        return None
    if configured not in {None, "AUTO", "ALL", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE"}:
        return None
    if configured == "ALL":
        return ManagementScope("ALL", position.position_level)
    field_id = _valid_id(actor.field_id)
    department_id = _valid_id(actor.department_id)
    division_id = _valid_id(actor.division_id)
    route_id = _valid_id(actor.routes_id)
    if not field_id or (division_id and not department_id) or (route_id and not division_id):
        return None
    assigned: ScopeKind = ("ROUTE" if route_id else "DIVISION" if division_id else
                           "DEPARTMENT" if department_id else "FIELD")
    kind = assigned if configured in {None, "AUTO"} else configured
    # Missing configured IDs must never broaden the scope.
    if kind in {"DEPARTMENT", "DIVISION", "ROUTE"} and not department_id:
        return None
    if kind in {"DIVISION", "ROUTE"} and not division_id:
        return None
    if kind == "ROUTE" and not route_id:
        return None
    return ManagementScope(kind, position.position_level, field_id, department_id, division_id, route_id)


def management_employee_filter(scope: ManagementScope):
    """Own subtree plus approved leaders assigned directly to its ancestors.

    An ancestor leader must have no deeper assignment. Never include a
    sibling department, division or route, or ordinary ancestor employees.
    """
    def missing(column):
        return or_(column.is_(None), column == 0)

    field = Employees.field_id == scope.field_id
    department = Employees.department_id == scope.department_id
    division = Employees.division_id == scope.division_id
    route = Employees.routes_id == scope.route_id
    if scope.kind == "FIELD":
        return field

    leader = Employees.position_id.in_(
        select(Position.position_id).where(
            Position.is_active.is_(True),
            Position.position_id.in_(TEAM_MANAGEMENT_POSITION_IDS),
        )
    )
    ancestors = [
        and_(field, missing(Employees.department_id),
             missing(Employees.division_id), missing(Employees.routes_id))
    ]
    subtree = and_(field, department)
    if scope.kind in {"DIVISION", "ROUTE"}:
        ancestors.append(and_(field, department, missing(Employees.division_id),
                              missing(Employees.routes_id)))
        subtree = and_(subtree, division)
    if scope.kind == "ROUTE":
        ancestors.append(and_(field, department, division, missing(Employees.routes_id)))
        subtree = and_(subtree, route)
    return or_(subtree, and_(leader, or_(*ancestors)))


def visible_management_employee_codes(db: Session, actor: Employees, *, team_only: bool = False, include_peers: bool = False, include_inactive: bool = False) -> list[str]:
    """Return team members and ancestor leaders for scoped attendance CRUD.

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
