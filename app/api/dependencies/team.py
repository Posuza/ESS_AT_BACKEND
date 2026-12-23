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
        position = db.get(Position, actor.position_id) if actor.position_id else None
        if not actor.is_active or not position or not position.is_active:
            raise denied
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
                mapping.position_id == actor.position_id,
                mapping.semantic_version == 1,
                mapping.state == 1,
                mapping.ended_at.is_(None),
                mapping.effective_at <= sql_func.current_timestamp(),
            )).all()
        if len(groups) != 1:
            raise denied
        group_key = groups[0]
        if isinstance(group_key, bytes):
            group_key = group_key.decode("utf-8")
        kind = TEAM_SCOPE_BY_GROUP.get(group_key)
        if kind is None:
            raise denied
        field = db.get(Field, actor.field_id) if actor.field_id and actor.field_id > 0 else None
        if not field or not field.is_active:
            raise denied
        if kind in {"DEPARTMENT", "DIVISION"}:
            department = db.get(Department, actor.department_id) if actor.department_id and actor.department_id > 0 else None
            if not department or not department.is_active or department.field_id != actor.field_id:
                raise denied
        if kind == "DIVISION":
            division = db.get(Divisions, actor.division_id) if actor.division_id and actor.division_id > 0 else None
            if not division or not division.is_active or division.field_id != actor.field_id or division.department_id != actor.department_id:
                raise denied
        return actor
    return optional_decorator(validate, func, parameter=parameter)
