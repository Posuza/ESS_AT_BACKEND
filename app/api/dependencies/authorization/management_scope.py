"""Position and organization visibility for management reads.

Action permissions remain in Policy & Authority; this module only determines
which employees appear in management views.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, or_, select, func
from sqlalchemy.orm import Session

from app.models.employees import Employees
from app.models.positions import Position
from app.models.roles import Role
from app.models.fields import Field
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.route import Route

ScopeKind = Literal["ALL", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE"]
HR_ADMIN_ROLES = {"admin", "super admin"}
HR_DEPARTMENT_ID = 12
HR_DIVISION_ID = 21
# Confirmed company position identities; preserve only previously approved positions.
TEAM_MANAGEMENT_POSITIONS = {1: "ผู้อำนวยการ", 2: "ผู้จัดการเขต", 3: "หัวหน้างานสายตรวจและประสานงาน", 5: "รองผู้อำนวยการ", 6: "รองผู้จัดการเขต", 7: "ผู้จัดการทั่วไป", 9: "ประธานกรรมการ", 10: "กรรมการผู้จัดการ", 11: "รองกรรมการผู้จัดการ", 12: "ผู้ช่วยกรรมการผู้จัดการ", 13: "ผู้จัดการทั่วไป", 14: "ผู้จัดการทั่วไปสายงานบริหาร", 15: "ผู้อำนวยการ", 16: "รองผู้อำนวยการ", 17: "ผู้ช่วยผู้อำนวยการ", 18: "ผู้จัดการ", 19: "รองผู้จัดการ", 20: "หัวหน้างาน"}
TEAM_MANAGEMENT_POSITION_IDS = frozenset(TEAM_MANAGEMENT_POSITIONS)


def is_hr_member(db: Session, actor: Employees) -> bool:
    if not actor.is_active or actor.department_id != HR_DEPARTMENT_ID or actor.division_id != HR_DIVISION_ID:
        return False
    department = db.get(Department, HR_DEPARTMENT_ID)
    division = db.get(Divisions, HR_DIVISION_ID)
    return bool(department and division and department.is_active and division.is_active
                and department.department_name.strip() == "ฝ่ายบริหารงานทั่วไป"
                and division.division_name.strip() == "ส่วนบริหารงานบุคคล"
                and division.department_id == department.department_id
                and actor.field_id == department.field_id == division.field_id)


def can_view_hr_workspace(db: Session, actor: Employees) -> bool:
    """Allow HR/admin and managers whose organization contains the HR division."""
    if actor.is_active not in (True, 1):
        return False
    role = db.get(Role, actor.role_id)
    if role and role.role_name.strip().lower() in HR_ADMIN_ROLES:
        return True
    if is_hr_member(db, actor):
        return True
    scope = resolve_management_scope(db, actor, team_only=True)
    if scope is None:
        return False
    if scope.kind == "ALL":
        return True
    hr_divisions = list(db.execute(
        select(Employees.field_id, Employees.department_id, Employees.division_id, Employees.routes_id)
        .where(Employees.department_id == HR_DEPARTMENT_ID, Employees.division_id == HR_DIVISION_ID, Employees.is_active.is_(True))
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
    if not position or not position.is_active or TEAM_MANAGEMENT_POSITIONS.get(position.position_id) != position.position_name.strip():
        return None
    # Shared positions do not store attendance management settings.
    # Preserve existing approved position eligibility and AUTO scope.
    configured = None
    field_id = _valid_id(actor.field_id)
    department_id = _valid_id(actor.department_id)
    division_id = _valid_id(actor.division_id)
    route_id = _valid_id(actor.routes_id)
    if not field_id or (division_id and not department_id) or (route_id and not division_id):
        return None
    field = db.get(Field, field_id)
    department = db.get(Department, department_id) if department_id else None
    division = db.get(Divisions, division_id) if division_id else None
    route = db.get(Route, route_id) if route_id else None
    if not field or not field.is_active:
        return None
    if department_id and (not department or not department.is_active or department.field_id != field_id):
        return None
    if division_id and (not division or not division.is_active or division.field_id != field_id or division.department_id != department_id):
        return None
    if route_id and (not route or not route.is_active):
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
    return ManagementScope(kind, 0, field_id, department_id, division_id, route_id)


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
            or_(*(and_(Position.position_id == key, func.trim(Position.position_name) == name) for key, name in TEAM_MANAGEMENT_POSITIONS.items())),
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


def hr_visible_employee_codes(db: Session, actor: Employees) -> list[str]:
    """HR membership permits own HR division reads; team scope remains independent."""
    codes = set(visible_management_employee_codes(db, actor, team_only=True))
    if is_hr_member(db, actor):
        codes.update(db.scalars(select(Employees.employee_code).where(
            Employees.is_active.is_(True), Employees.field_id == actor.field_id,
            Employees.department_id == HR_DEPARTMENT_ID, Employees.division_id == HR_DIVISION_ID)))
    return sorted(codes)


def resolve_workspace_scope(db: Session, actor: Employees, *, team_only: bool = False) -> ManagementScope | None:
    """Report/workspace scope: HR is company-wide; Team always uses position scope."""
    from ..simple_authorize import can_manage_hr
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
