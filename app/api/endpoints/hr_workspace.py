"""HR attendance administration. No role/password/policy-grant editing is exposed here."""
from __future__ import annotations

from datetime import datetime, date
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import (
    authen,
    authorize,
    simple_authorize,
    check_registered_action,
    require_hr_or_admin,
    require_hr_scope,
)
from app.core import get_db
from app.models.employees import Employees
from app.models.audit_logs import AuditLog
from app.models.roles import Role
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.site_location import SiteLocation
from app.schemas.site_location import SiteLocationBase, SiteLocationCreate, SiteLocationUpdate
from app.services.site_location import SiteLocationService
from app.api.dependencies.authorization.management_scope import visible_management_employee_codes, hr_visible_employee_codes
from app.services.hr_workspace import _full_hr_access, build_hr_workspace, protected_company_account

router = APIRouter(prefix="/hr", tags=["hr_workspace"])


require_hr_reader = require_hr_scope


def _employee_policy_permission(db: Session, actor: Employees, target: Employees, operation: str, fields: set[str] | None = None) -> None:
    """Fail closed unless the registered employee action is active and policy allows the target."""
    if not _full_hr_access(db, actor) and target.employee_code not in visible_management_employee_codes(db, actor, team_only=True):
        raise HTTPException(status_code=403, detail="Employee is outside management scope")
    check_registered_action(
        db, actor, target, code=f"employee.{operation}",
        resource="employee", operation=operation,
        changed_fields=tuple(sorted(fields or ())),
    )


def _audit_employee_write(db: Session, actor: Employees, target: Employees, request: Request, action: str, changes: dict) -> None:
    # Same transaction as the employee mutation: failure aborts the write.
    db.add(AuditLog(
        employee_code=actor.employee_code,
        user_name=actor.employee_code,
        ip_address=(request.client.host if request.client else "unknown"),
        action=json.dumps({"type": action, "target": target.employee_code, "changes": changes}, ensure_ascii=False, default=str),
    ))


class EmployeeHRUpdate(BaseModel):
    first_name: str = Field(min_length=1, max_length=150)
    last_name: str = Field(min_length=1, max_length=150)
    department_id: int = Field(gt=0)
    division_id: int = Field(gt=0)
    phone_number: str | None = Field(default=None, max_length=10)
    email: str | None = Field(default=None, max_length=100)


@router.get("/workspace")
@authen.employee
# @authorize.hr_scope
# @simple_authorize.hr_read
@simple_authorize.hr
def workspace(
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    return build_hr_workspace(db, actor)


@router.get("/employees/{employee_code}")
@authen.employee
# @authorize.hr_scope
# @simple_authorize.hr_read
@simple_authorize.hr
def hr_employee_detail(
    employee_code: str,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    employee = db.get(Employees, employee_code)
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    if not _full_hr_access(db, actor) and employee_code not in hr_visible_employee_codes(db, actor):
        raise HTTPException(status_code=404, detail="Employee not found")
    role = db.get(Role, employee.role_id)
    return {
        "employee_code": employee.employee_code,
        "first_name": employee.first_name, "last_name": employee.last_name,
        "role_name": role.role_name if role else None,
        "department_id": employee.department_id, "division_id": employee.division_id,
        "field_id": employee.field_id, "position_id": employee.position_id,
        "birth_date": employee.birth_date.isoformat() if employee.birth_date else None,
        "start_date": employee.start_date.isoformat() if employee.start_date else None,
        "leave_date": employee.leave_date.isoformat() if employee.leave_date else None,
        "phone_number": employee.phone_number, "email": employee.email,
        "is_active": bool(employee.is_active),
    }


@router.patch("/employees/{employee_code}")
@authen.employee
# @authorize.hr_scope
# @simple_authorize.hr_read
@simple_authorize.hr
def update_employee(
    employee_code: str,
    payload: EmployeeHRUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    employee = db.get(Employees, employee_code)
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    # _employee_policy_permission(db, actor, employee, "update", set(payload.model_fields_set))
    if not simple_authorize.can_update_hr_employee(db, actor, employee):
        raise HTTPException(status_code=403, detail="HR employee write access denied")
    if protected_company_account(db, employee):
        raise HTTPException(status_code=403, detail="Privileged employee accounts require a separate approval workflow")
    previous = {field: getattr(employee, field) for field in payload.model_fields_set}
    department = db.get(Department, payload.department_id)
    division = db.get(Divisions, payload.division_id)
    if department is None or not department.is_active or division is None or not division.is_active:
        raise HTTPException(status_code=400, detail="Active department and division required")
    if division.department_id != department.department_id:
        raise HTTPException(status_code=400, detail="Division does not belong to selected department")
    if department.field_id != employee.field_id or division.field_id != employee.field_id:
        raise HTTPException(status_code=400, detail="Department/division must match employee field")
    if payload.email:
        duplicate = db.scalar(select(Employees.employee_code).where(Employees.email == payload.email,
                          Employees.employee_code != employee_code))
        if duplicate:
            raise HTTPException(status_code=409, detail="Email is already registered")
    employee.first_name = payload.first_name.strip()
    employee.last_name = payload.last_name.strip()
    employee.department_id = payload.department_id
    employee.division_id = payload.division_id
    employee.email = payload.email.strip() if payload.email else None
    employee.phone_number = payload.phone_number.strip() if payload.phone_number else None
    employee.updated_by = actor.employee_code
    employee.updated_at = datetime.now()
    current = {field: getattr(employee, field) for field in previous}
    changes = {field: {"before": previous[field], "after": current[field]} for field in previous if previous[field] != current[field]}
    if changes:
        _audit_employee_write(db, actor, employee, request, "HR_EMPLOYEE_UPDATED", changes)
    db.commit()
    return {"ok": True, "employee_code": employee_code}


class EmployeeStatusUpdate(BaseModel):
    is_active: bool
    reason: str = Field(min_length=8, max_length=500)


@router.patch("/employees/{employee_code}/status")
@authen.employee
# @authorize.hr_scope
# @simple_authorize.hr_read
@simple_authorize.hr
def change_employee_status(
    employee_code: str,
    payload: EmployeeStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    employee = db.get(Employees, employee_code)
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    if actor.employee_code == employee_code or protected_company_account(db, employee):
        raise HTTPException(status_code=403, detail="Cannot change own or privileged account status")
    # The evaluator denies inactive targets. Reactivation needs independent approval.
    if payload.is_active or not employee.is_active:
        raise HTTPException(status_code=409, detail="Reactivation requires a separately approved workflow")
    # _employee_policy_permission(db, actor, employee, "update", {"is_active"})
    if not simple_authorize.can_update_hr_employee(db, actor, employee):
        raise HTTPException(status_code=403, detail="HR employee write access denied")
    employee.is_active = False
    employee.updated_by = actor.employee_code
    employee.updated_at = datetime.now()
    _audit_employee_write(db, actor, employee, request, "HR_EMPLOYEE_DEACTIVATED", {
        "is_active": {"before": True, "after": False}, "reason": payload.reason.strip(),
    })
    db.commit()
    return {"ok": True, "employee_code": employee_code, "is_active": False}


@router.post("/locations", status_code=201)
@authen.employee
# @authorize.hr
@simple_authorize.hr
def create_hr_location(
    payload: SiteLocationBase,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    location = SiteLocationService.create_site_location(
        db=db,
        payload=SiteLocationCreate.model_validate({**payload.model_dump(), "created_by": actor.employee_code}),
    )
    return {"id": location.location_id, "ok": True}


@router.patch("/locations/{location_id}")
@authen.employee
# @authorize.hr
@simple_authorize.hr
def update_hr_location(
    location_id: int,
    payload: SiteLocationUpdate,
    db: Session = Depends(get_db),
    actor: Employees = None,
) -> dict:
    location = db.get(SiteLocation, location_id)
    if location is None:
        raise HTTPException(status_code=404, detail="Location not found")
    changes = payload.model_dump(exclude_unset=True, exclude={"updated_by"})
    for name, value in changes.items():
        if value is not None or name in {"remark"}:
            setattr(location, name, value)
    location.updated_by = actor.employee_code
    location.updated_at = datetime.now()
    db.commit()
    return {"id": location_id, "ok": True}

# Management governance router is composed here to avoid replacing the shared API registry.
from .hr_governance import router as governance_router
# router.include_router(governance_router)  # Legacy governance isolated pending redesign.
