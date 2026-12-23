"""TEAM authorization rules and endpoint guards."""
from __future__ import annotations
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from app.core.db.engine import get_db
from app.core.registries import dependencies_message as messages
from app.models.employees import Employees
from app.core.at_auditlog import set_audit_context
from app.core.registries import response_helper
from app.core.security.employee_status import is_employee_active
from app.core.security.request_actor import extract_actor_employee_code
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


def resolve_team_scope(db: Session, actor: Employees) -> ManagementScope | None:
    if actor.is_active not in (True, 1):
        return None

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


def visible_team_employee_codes(db: Session, actor: Employees, *, include_peers: bool = False, include_inactive: bool = False) -> list[str]:
    scope = resolve_team_scope(db, actor)
    if scope is None:
        return []
    query = select(Employees.employee_code).where(management_employee_filter(scope))
    if not include_inactive:
        query = query.where(Employees.is_active.is_(True))
    return list(db.scalars(query.order_by(Employees.employee_code)))



def team_required(func=None, *, parameter=None):
    def validate(
        request: Request,
        db: Session = Depends(get_db),
    ) -> Employees:
        employee_code = extract_actor_employee_code(request)
        employee = db.query(Employees).filter(Employees.employee_code == employee_code).first()
        if employee is None:
            raise response_helper.error("AUTH.ER_AUTH_1009")
        if not is_employee_active(db, employee_code):
            raise response_helper.error("AUTH.ER_AUTH_1007")
        name = (
            f"{employee.first_name or ''} {employee.last_name or ''}".strip()
            or employee.email
            or employee.employee_code
        )
        set_audit_context(request=request, user_name=name, employee_code=employee.employee_code)
        actor = employee
        if resolve_team_scope(db, actor) is None:
            raise HTTPException(status_code=403, detail=messages.MANAGEMENT_SCOPE_REQUIRED)
        return actor
    return optional_decorator(validate, func, parameter=parameter)
