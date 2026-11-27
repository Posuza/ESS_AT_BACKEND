"""HR attendance administration. No role/password/policy-grant editing is exposed here."""
from __future__ import annotations

from datetime import datetime, date
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_employee
from app.core import get_db
from app.core.constants import DBConstants
from app.models.employees import Employees
from app.models.action_registry import ActionRegistryRecord
from app.models.audit_logs import AuditLog
from app.api.endpoints.management_overview import _active_context
from app.authorization.runtime import _identity
from app.authorization.evaluator import decide
from app.models.roles import Role
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.fields import Field as OrganizationField
from app.models.positions import Position
from app.models.shift import Shift
from app.models.attendance_schedule import AttendanceSchedule, AttendanceScheduleAssignment, AttendanceScheduleItem, AttendanceScheduleOverride
from app.models.policy import PolicyRecord
from app.models.site_location import SiteLocation
from app.schemas.site_location import SiteLocationBase, SiteLocationCreate, SiteLocationUpdate
from app.services.site_location import SiteLocationService

router = APIRouter(prefix="/hr", tags=["hr_workspace"])


def require_hr_or_admin(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    role = db.get(Role, actor.role_id)
    if role is None or role.role_name.strip().lower() not in {"hr", "admin", "super admin"}:
        raise HTTPException(status_code=403, detail="HR or Admin role required")
    return actor


def _employee_policy_permission(db: Session, actor: Employees, target: Employees, operation: str, fields: set[str] | None = None) -> None:
    """Fail closed unless the registered employee action is active and policy allows the target."""
    action_code = f"employee.{operation}"
    action = db.scalar(select(ActionRegistryRecord).where(ActionRegistryRecord.action_code == action_code))
    if action is None or not action.is_active:
        raise HTTPException(status_code=403, detail=f"{action_code} is not active in authorization registry")
    try:
        definition = json.loads(action.action_json)
    except (TypeError, ValueError):
        raise HTTPException(status_code=403, detail="Invalid action definition")
    if not isinstance(definition, dict) or definition.get("resource") != "employee" or definition.get("operation") != operation:
        raise HTTPException(status_code=403, detail="Action definition mismatch")
    assignments, authorities, policies = _active_context(db)
    decision = decide(
        actor=_identity(actor), target=_identity(target), resource="employee", operation=operation,
        day=date.today(), assignments=assignments, authorities=authorities, policies=policies,
        changed_fields=sorted(fields or ()),
    )
    if decision.result != "ALLOW":
        raise HTTPException(status_code=403, detail=f"Employee {operation} not authorized: {decision.reason}")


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
def workspace(
    db: Session = Depends(get_db),
    _actor: Employees = Depends(require_hr_or_admin),
) -> dict:
    departments = list(db.scalars(select(Department).order_by(Department.department_name)))
    divisions = list(db.scalars(select(Divisions).order_by(Divisions.division_name)))
    employees = list(db.scalars(select(Employees).order_by(Employees.employee_code)))
    fields = list(db.scalars(select(OrganizationField).order_by(OrganizationField.field_name)))
    positions = list(db.scalars(select(Position).order_by(Position.position_name)))
    shifts = list(db.scalars(select(Shift).order_by(Shift.shift_id)))
    schedules = list(db.scalars(select(AttendanceSchedule).where(AttendanceSchedule.operational.is_(True)).order_by(AttendanceSchedule.schedule_id)))
    schedule_items = list(db.scalars(select(AttendanceScheduleItem).where(
        AttendanceScheduleItem.schedule_id.in_([s.schedule_id for s in schedules]),
        AttendanceScheduleItem.is_current.is_(True),
    ).order_by(AttendanceScheduleItem.sequence_no)))
    assignments = list(db.scalars(select(AttendanceScheduleAssignment).order_by(AttendanceScheduleAssignment.schedule_assign_id.desc())))
    overrides = list(db.scalars(select(AttendanceScheduleOverride).where(
        AttendanceScheduleOverride.is_active.is_(True)).order_by(
        AttendanceScheduleOverride.work_date.desc(), AttendanceScheduleOverride.override_id.desc())))
    policies = list(db.scalars(select(PolicyRecord).order_by(PolicyRecord.policy_code)))
    locations = list(db.scalars(select(SiteLocation).order_by(SiteLocation.location_id)))
    return {
        "employees": [{"employee_code": e.employee_code, "first_name": e.first_name,
                       "last_name": e.last_name, "field_id": e.field_id,
                       "department_id": e.department_id, "division_id": e.division_id,
                       "position_id": e.position_id, "phone_number": e.phone_number,
                       "email": e.email, "is_active": bool(e.is_active)} for e in employees],
        "fields": [{"id": f.field_id, "name": f.field_name} for f in fields],
        "departments": [{"id": d.department_id, "name": d.department_name, "field_id": d.field_id} for d in departments if d.is_active],
        "divisions": [{"id": d.division_id, "name": d.division_name, "department_id": d.department_id} for d in divisions if d.is_active],
        "positions": [{"id": p.position_id, "name": p.position_name} for p in positions],
        "shifts": [{"id": s.shift_id, "name": s.shift_name, "code": s.shift_code,
                    "start": str(s.start_time)[:5], "end": str(s.end_time)[:5], "is_active": bool(s.is_active),
                    "crosses_midnight": bool(s.crosses_midnight), "break_minutes": s.break_minutes,
                    "break_start_time": str(s.break_start_time)[:5] if s.break_start_time else None,
                    "break_end_time": str(s.break_end_time)[:5] if s.break_end_time else None,
                    "work_minutes": s.work_minutes, "grace_in_minutes": s.grace_in_minutes, "grace_out_minutes": s.grace_out_minutes,
                    "checkin_open_before_minutes": s.checkin_open_before_minutes, "checkin_open_after_minutes": s.checkin_open_after_minutes,
                    "checkout_open_before_minutes": s.checkout_open_before_minutes, "checkout_open_after_minutes": s.checkout_open_after_minutes,
                    "overtime_mode": s.overtime_mode,
                    "overtime_start_time": str(s.overtime_start_time)[:5] if s.overtime_start_time else None,
                    "overtime_end_time": str(s.overtime_end_time)[:5] if s.overtime_end_time else None,
                    "effective_from": s.effective_from.isoformat() if s.effective_from else None,
                    "effective_to": s.effective_to.isoformat() if s.effective_to else None,
                    "created_by": s.created_by, "updated_by": s.updated_by,
                    "created_at": s.created_at.isoformat() if s.created_at else None,
                    "updated_at": s.updated_at.isoformat() if s.updated_at else None} for s in shifts],
        "schedules": [{"operational":bool(s.operational), "id": s.schedule_id, "code": s.schedule_code, "name": s.schedule_name,
                       "period_type": s.period_type, "period_count": s.period_count,
                       "design_type": s.design_type,
                       "period_start": s.period_start.isoformat() if s.period_start else None,
                       "period_end": s.period_end.isoformat() if s.period_end else None,
                       "repeat_enabled": bool(s.repeat_enabled), "repeat_type": s.repeat_type,
                       "repeat_interval": s.repeat_interval, "version": s.version,
                       "lifecycle_status": s.lifecycle_status, "is_current": bool(s.is_current),
                       "is_active": bool(s.is_active), "created_by": s.created_by, "updated_by": s.updated_by,
                       "created_at": s.created_at.isoformat() if s.created_at else None,
                       "updated_at": s.updated_at.isoformat() if s.updated_at else None,
                       "items": [{"id": i.schedule_item_id, "sequence_no": i.sequence_no,
                           "match_type": i.match_type,
                           "specific_date": i.specific_date.isoformat() if i.specific_date else None,
                           "cycle_week": i.cycle_week, "weekday": i.weekday,
                           "type": i.day_type, "shift_id": i.shift_id,
                           "work_mode": i.work_mode,
                           "planned_start_time": str(i.planned_start_time)[:5] if i.planned_start_time else None,
                           "planned_end_time": str(i.planned_end_time)[:5] if i.planned_end_time else None,
                           "reason": i.reason, "item_version": i.item_version,
                           "lifecycle_status": i.lifecycle_status, "is_current": bool(i.is_current),
                           "created_at": i.created_at.isoformat() if i.created_at else None,
                           "updated_at": i.updated_at.isoformat() if i.updated_at else None}
                           for i in schedule_items if i.schedule_id == s.schedule_id]} for s in schedules],
        "assignments": [{"id": a.schedule_assign_id, "scope": a.target_scope, "target_id": a.target_id,
                         "schedule_id": a.schedule_id, "from": a.effective_from.isoformat(),
                         "to": a.effective_to.isoformat() if a.effective_to else None,
                         "checkin_location_type": a.checkin_location_type, "checkin_location_id": a.checkin_location_id,
                         "checkout_location_type": a.checkout_location_type, "checkout_location_id": a.checkout_location_id,
                         "reason": a.reason, "created_by": a.created_by, "updated_by": a.updated_by,
                         "priority": a.priority, "lifecycle_status": a.lifecycle_status,
                         "created_at": a.created_at.isoformat() if a.created_at else None,
                         "updated_at": a.updated_at.isoformat() if a.updated_at else None,
                         "is_active": bool(a.is_active)} for a in assignments],
        "overrides": [{"id": o.override_id, "schedule_assign_id": o.schedule_assign_id,
                       "work_date": o.work_date.isoformat(), "scope": o.target_scope, "target_id": o.target_id,
                       "day_type": o.day_type, "shift_id": o.shift_id, "work_mode": o.work_mode,
                       "planned_start_time": str(o.planned_start_time)[:5] if o.planned_start_time else None,
                       "planned_end_time": str(o.planned_end_time)[:5] if o.planned_end_time else None,
                       "priority": o.priority, "reason": o.reason, "approval_status": o.approval_status,
                       "is_active": bool(o.is_active), "requested_by": o.requested_by,
                       "requested_at": o.requested_at.isoformat() if o.requested_at else None,
                       "approved_by": o.approved_by,
                       "approved_at": o.approved_at.isoformat() if o.approved_at else None}
                      for o in overrides],
        "locations": [{"id": l.location_id, "contract_code": l.contract_code, "name": l.location_name, "latitude": float(l.latitude), "longitude": float(l.longitude), "radius_meter": l.radius_meter, "grace_meter": l.grace_meter, "remark": l.remark, "radius_status": l.radius_status, "radius_status_color": l.radius_status_color, "remark_status": l.radius_status, "location_detail": l.location_detail, "is_active": bool(l.is_active),
                         "created_by": l.created_by, "updated_by": l.updated_by,
                         "created_at": l.created_at.isoformat() if l.created_at else None,
                         "updated_at": l.updated_at.isoformat() if l.updated_at else None} for l in locations],
        "policies": [{"code": p.policy_code, "name": p.policy_name,
                      "category": p.policy_category, "status": p.status} for p in policies],
    }


@router.get("/employees/{employee_code}")
def hr_employee_detail(
    employee_code: str,
    db: Session = Depends(get_db),
    actor: Employees = Depends(require_hr_or_admin),
) -> dict:
    employee = db.get(Employees, employee_code)
    if employee is None:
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
def update_employee(
    employee_code: str,
    payload: EmployeeHRUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: Employees = Depends(require_hr_or_admin),
) -> dict:
    employee = db.get(Employees, employee_code)
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    _employee_policy_permission(db, actor, employee, "update", set(payload.model_fields_set))
    if employee.role_id in {1, 2, 90}:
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
def change_employee_status(
    employee_code: str,
    payload: EmployeeStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: Employees = Depends(require_hr_or_admin),
) -> dict:
    employee = db.get(Employees, employee_code)
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    if actor.employee_code == employee_code or employee.role_id in {1, 2, 90}:
        raise HTTPException(status_code=403, detail="Cannot change own or privileged account status")
    # The evaluator denies inactive targets. Reactivation needs independent approval.
    if payload.is_active or not employee.is_active:
        raise HTTPException(status_code=409, detail="Reactivation requires a separately approved workflow")
    _employee_policy_permission(db, actor, employee, "update", {"is_active"})
    employee.is_active = False
    employee.updated_by = actor.employee_code
    employee.updated_at = datetime.now()
    _audit_employee_write(db, actor, employee, request, "HR_EMPLOYEE_DEACTIVATED", {
        "is_active": {"before": True, "after": False}, "reason": payload.reason.strip(),
    })
    db.commit()
    return {"ok": True, "employee_code": employee_code, "is_active": False}


@router.post("/locations", status_code=201)
def create_hr_location(
    payload: SiteLocationBase,
    db: Session = Depends(get_db),
    actor: Employees = Depends(require_hr_or_admin),
) -> dict:
    location = SiteLocationService.create_site_location(
        db=db,
        payload=SiteLocationCreate.model_validate({**payload.model_dump(), "created_by": actor.employee_code}),
    )
    return {"id": location.location_id, "ok": True}


@router.patch("/locations/{location_id}")
def update_hr_location(
    location_id: int,
    payload: SiteLocationUpdate,
    db: Session = Depends(get_db),
    actor: Employees = Depends(require_hr_or_admin),
) -> dict:
    location = db.get(SiteLocation, location_id)
    if location is None:
        raise HTTPException(status_code=404, detail="Location not found")
    changes = payload.model_dump(exclude_unset=True, exclude={"updated_by"})
    if "radius_status" in changes:
        changes["radius_status"] = changes["radius_status"] or DBConstants.DEFAULT_RADIUS_STATUS
        if changes["radius_status"] == DBConstants.DEFAULT_RADIUS_STATUS and not changes.get("radius_status_color"):
            changes["radius_status_color"] = DBConstants.DEFAULT_RADIUS_STATUS_COLOR
    elif "radius_status_color" in changes and changes["radius_status_color"] is None and location.radius_status == DBConstants.DEFAULT_RADIUS_STATUS:
        changes["radius_status_color"] = DBConstants.DEFAULT_RADIUS_STATUS_COLOR
    for name, value in changes.items():
        if value is not None or name in {"remark", "radius_status_color"}:
            setattr(location, name, value)
    location.updated_by = actor.employee_code
    location.updated_at = datetime.now()
    db.commit()
    return {"id": location_id, "ok": True}

# Management governance router is composed here to avoid replacing the shared API registry.
from .hr_governance import router as governance_router
router.include_router(governance_router)
