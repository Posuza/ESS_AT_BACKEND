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


from sqlalchemy import and_, func as sql_func, select

from app.models.positions import Position
from app.models.fields import Field
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.rbac import RbacCapabilityGroup, RbacPositionMapping

TEAM_SCOPE_BY_GROUP = {
    "EXECUTIVE": "FIELD",
    "REGIONAL_DIRECTOR": "DEPARTMENT",
    "DISTRICT_MANAGER": "DIVISION",
}


def position_scope(db, position_id):
    position = db.get(Position, position_id) if position_id else None
    if not position or not position.is_active:
        return None
    m, g = RbacPositionMapping, RbacCapabilityGroup
    groups = db.scalars(select(m.group_key).join(g, and_(
        g.consumer_key == m.consumer_key, g.group_key == m.group_key,
        g.semantic_version == m.semantic_version,
    )).where(m.consumer_key == "PRMS", m.position_id == position_id,
        m.semantic_version == 1, m.state == 1, m.ended_at.is_(None),
        m.effective_at <= sql_func.current_timestamp()).limit(2)).all()
    if len(groups) != 1:
        return None
    key = groups[0].decode("utf-8") if isinstance(groups[0], bytes) else groups[0]
    return TEAM_SCOPE_BY_GROUP.get(key)

def team_scope(db, actor):
    if not actor or not actor.is_active:
        return None
    kind = position_scope(db, actor.position_id)
    field = db.get(Field, actor.field_id) if actor.field_id and actor.field_id > 0 else None
    if not kind or not field or not field.is_active:
        return None
    if kind in {"DEPARTMENT", "DIVISION"}:
        department = db.get(Department, actor.department_id) if actor.department_id and actor.department_id > 0 else None
        if not department or not department.is_active or department.field_id != actor.field_id:
            return None
    if kind == "DIVISION":
        division = db.get(Divisions, actor.division_id) if actor.division_id and actor.division_id > 0 else None
        if not division or not division.is_active or division.field_id != actor.field_id or division.department_id != actor.department_id:
            return None
    return kind

def team_employee_codes(db, actor):
    kind = team_scope(db, actor)
    if not kind:
        return []
    query = select(Employees.employee_code).where(Employees.is_active.is_(True), Employees.field_id == actor.field_id)
    if kind in {"DEPARTMENT", "DIVISION"}:
        query = query.where(Employees.department_id == actor.department_id)
    if kind == "DIVISION":
        query = query.where(Employees.division_id == actor.division_id)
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
        denied = HTTPException(status_code=403, detail=messages.MANAGEMENT_SCOPE_REQUIRED)
        if team_scope(db, actor) is None:
            raise denied
        return actor
    return optional_decorator(validate, func, parameter=parameter)
