"""Shared HR/team workspace data builder; callers enforce their route access."""
from __future__ import annotations

import json
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies.authorization.context import load_active_context
from app.api.dependencies.authorization.evaluator import decide
from app.api.dependencies.authorization.runtime import _identity
from app.models.action_registry import ActionRegistryRecord
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.employees import Employees
from app.models.fields import Field as OrganizationField
from app.models.policy import PolicyRecord
from app.models.positions import Position
from app.models.roles import Role
from app.models.shift_template import ShiftTemplate
from app.models.site_location import SiteLocation
from app.services.site_location import location_owner_codes, location_assigned
from app.api.dependencies.authorization.management_scope import visible_management_employee_codes, hr_visible_employee_codes


def _full_hr_access(db: Session, actor: Employees) -> bool:
    from app.api.dependencies.simple_authorize import can_manage_hr
    return can_manage_hr(db, actor)


def protected_company_account(db: Session, target: Employees) -> bool:
    role = db.get(Role, target.role_id)
    return role is None or target.role_id == 90 or role.role_name.strip().lower() in {"admin", "super admin", "hr"}


def build_hr_workspace(db: Session, actor: Employees, *, include_self: bool = False, team_mode: bool = False) -> dict:
    full_access = not team_mode and _full_hr_access(db, actor)
    visible_codes = (set(visible_management_employee_codes(db, actor, team_only=True)) if team_mode else None if full_access else set())
    if visible_codes is not None and include_self:
        visible_codes.add(actor.employee_code)
    departments = list(db.scalars(select(Department).order_by(Department.department_name)))
    divisions = list(db.scalars(select(Divisions).order_by(Divisions.division_name)))
    employee_query = select(Employees).order_by(Employees.employee_code)
    if visible_codes is not None:
        employee_query = employee_query.where(Employees.employee_code.in_(visible_codes))
    employees = list(db.scalars(employee_query))
    # update_action = db.scalar(select(ActionRegistryRecord).where(ActionRegistryRecord.action_code == "employee.update"))
    # try:
    #     update_definition = json.loads(update_action.action_json) if update_action else None
    # except (TypeError, ValueError):
    #     update_definition = None
    # update_enabled = bool(update_action and update_action.is_active and update_action.default_approval in {"NONE", "BY_POLICY"} and isinstance(update_definition, dict)
    #                       and update_definition.get("resource") == "employee"
    #                       and update_definition.get("operation") == "update")
    # assignments, authorities, policy_map = load_active_context(db) if update_enabled else ([], {}, {})
    # editable_fields = {"first_name", "last_name", "department_id", "division_id", "phone_number", "email"}
    # def can_update(target: Employees) -> bool:
    #     if not update_enabled or protected_company_account(db, target) or not target.is_active:
    #         return False
    #     verdict = decide(actor=_identity(actor), target=_identity(target), resource="employee", operation="update",
    #                      day=date.today(), assignments=assignments, authorities=authorities, policies=policy_map,
    #                      changed_fields=sorted(editable_fields))
    #     return verdict.result == "ALLOW"
    from app.api.dependencies.simple_authorize import can_update_hr_employee

    def can_update(target: Employees) -> bool:
        return not team_mode and can_update_hr_employee(db, actor, target)
    fields = list(db.scalars(select(OrganizationField).order_by(OrganizationField.field_name)))
    positions = list(db.scalars(select(Position).order_by(Position.position_name)))
    shifts = list(db.scalars(select(ShiftTemplate).where(ShiftTemplate.mark_flag.is_(False)).order_by(ShiftTemplate.shift_template_code)))
    # policies = list(db.scalars(select(PolicyRecord).order_by(PolicyRecord.policy_code))) if full_access else []
    policies = []  # Legacy governance is isolated from the core workspace.
    locations = list(db.scalars(select(SiteLocation).order_by(SiteLocation.location_id)))
    location_owners = None if full_access else {actor.employee_code, *visible_management_employee_codes(db, actor, team_only=True)}
    if not full_access:
        field_ids = {e.field_id for e in employees}
        department_ids = {e.department_id for e in employees}
        division_ids = {e.division_id for e in employees}
        fields = [f for f in fields if f.field_id in field_ids]
        departments = [d for d in departments if d.department_id in department_ids]
        divisions = [d for d in divisions if d.division_id in division_ids]
    return {
        "employees": [{"employee_code": e.employee_code, "first_name": e.first_name,
                       "last_name": e.last_name, "field_id": e.field_id,
                       "department_id": e.department_id, "division_id": e.division_id,
                       "position_id": e.position_id, "phone_number": e.phone_number,
                       "email": e.email, "is_active": bool(e.is_active), "can_update": can_update(e)} for e in employees],
        "fields": [{"id": f.field_id, "name": f.field_name} for f in fields],
        "departments": [{"id": d.department_id, "name": d.department_name, "field_id": d.field_id} for d in departments if d.is_active],
        "divisions": [{"id": d.division_id, "name": d.division_name, "department_id": d.department_id} for d in divisions if d.is_active],
        "positions": [{"id": p.position_id, "name": p.position_name} for p in positions],
        "shifts": [{"id": s.shift_code, "shift_code": s.shift_code, "shift_template_code": s.shift_template_code, "template_id": s.shift_template_code, "name": s.shift_name, "code": s.shift_code,
                    "start": str(s.start_time)[:5], "end": str(s.end_time)[:5], "is_active": bool(s.is_active),
                    # ESS_TEMPLATE_LOCATIONS_V1
                    "checkin_location_type": s.checkin_location_type, "checkin_location_id": s.checkin_location_id, "checkin_group_code": s.checkin_group_code, "checkout_location_type": s.checkout_location_type, "checkout_location_id": s.checkout_location_id, "checkout_group_code": s.checkout_group_code,
                    "shift_type": s.shift_type, "crosses_midnight": bool(s.crosses_midnight), "break_minutes": s.break_minutes,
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
        "schedules": [],
        "assignments": [],
        "overrides": [],
        "locations": [{"can_manage": location_owners is None or l.created_by in location_owners, "is_assigned": location_assigned(db, l.location_code), "id": l.location_id, "location_code": l.location_code, "contract_code": l.contract_code, "name": l.location_name, "latitude": float(l.latitude), "longitude": float(l.longitude), "radius_meter": l.radius_meter, "grace_meter": l.grace_meter, "remark": l.remark, "location_detail": l.location_detail, "is_active": bool(l.is_active),
                         "created_by": l.created_by, "updated_by": l.updated_by,
                         "created_at": l.created_at.isoformat() if l.created_at else None,
                         "updated_at": l.updated_at.isoformat() if l.updated_at else None} for l in locations],
        "policies": [{"code": p.policy_code, "name": p.policy_name,
                      "category": p.policy_category, "status": p.status} for p in policies],
    }
