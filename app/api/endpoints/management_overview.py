from __future__ import annotations

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.policy_runtime.evaluator import decide
from app.services.policy_runtime.context import load_active_context
from app.services.policy_runtime.runtime import _identity
from app.core import get_db
from app.api.dependencies.employee import employee_required
from app.models.action_registry import ActionRegistryRecord
from app.models.policy import PolicyRecord
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.employees import Employees
from app.models.positions import Position
from app.models.fields import Field
from app.models.route import Route
from app.models.site_location import SiteLocation
from app.services.attendance_schedule import resolve_attendance_plan
from app.api.dependencies.team import team_required, visible_management_employee_codes
from app.api.dependencies.hr import hr_required
from app.api.dependencies.admin import admin_required
from app.models.roles import Role

router = APIRouter(prefix="/management", tags=["management"])


_active_context = load_active_context


def _overview(db, actor, work_date, visible_codes):
    actor_code = actor.employee_code

    role = db.get(Role, actor.role_id)
    is_hr = role is not None and role.role_name.strip().lower() in {"hr", "admin", "super admin"}
    today = datetime.now(ZoneInfo("Asia/Bangkok")).date()
    selected_date = work_date or today

    employee_rows = db.execute(
        select(
            Employees.employee_code, Employees.first_name, Employees.last_name,
            Employees.field_id,
            Employees.department_id, Employees.division_id, Employees.routes_id,
            Department.department_name, Divisions.division_name, Field.field_name,
            Route.route_name, Position.position_name,
        )
        .outerjoin(Department, Department.department_id == Employees.department_id)
        .outerjoin(Divisions, Divisions.division_id == Employees.division_id)
        .outerjoin(Position, Position.position_id == Employees.position_id)
        .outerjoin(Field, Field.field_id == Employees.field_id)
        .outerjoin(Route, Route.route_id == Employees.routes_id)
        .where(Employees.is_active.is_(True), Employees.employee_code.in_(visible_codes))
        .order_by(Employees.employee_code)
    ).mappings()
    employees = []
    for row in employee_rows:
        plan = resolve_attendance_plan(db, row["employee_code"], selected_date)
        site_ids = set()
        if plan:
            site_ids = {site_id for site_id in (plan.checkin_location_id, plan.checkout_location_id) if site_id is not None}
        site_names = sorted({site.location_name for site_id in site_ids if (site := db.get(SiteLocation, site_id)) is not None})
        employees.append({
            "employee_code": row["employee_code"], "first_name": row["first_name"],
            "last_name": row["last_name"], "field_id": row["field_id"],
            "department_id": row["department_id"],
            "division_id": row["division_id"],
            "department_name": row["department_name"], "division_name": row["division_name"],
            "field_name": row["field_name"], "route_name": row["route_name"],
            "position_name": row["position_name"],
            "zone_name": None,
            "shift_name": (plan.snapshot or {}).get("shift_name") if plan else None,
            "assigned_location_names": site_names,
        })

    can_read_policies = False
    visible_policies = []
    return {
        "actor": actor_code, "work_date": selected_date.isoformat(), "capabilities": {"employee_read": bool(employees), "policy_read": can_read_policies},
        "employees": employees, "policies": visible_policies,
    }


@router.get("/team/overview")
@team_required(parameter="actor")
def team_overview(work_date: date | None = Query(default=None), db: Session = Depends(get_db), actor: Employees = None):
    codes = visible_management_employee_codes(db, actor, team_only=True, include_peers=True)
    return _overview(db, actor, work_date, codes)


@router.get("/hr/overview")
@hr_required(parameter="actor")
def hr_overview(work_date: date | None = Query(default=None), db: Session = Depends(get_db), actor: Employees = None):
    codes = list(db.scalars(select(Employees.employee_code).where(Employees.is_active.is_(True))))
    return _overview(db, actor, work_date, codes)


@router.get("/admin/overview")
@admin_required(parameter="actor")
def admin_overview(work_date: date | None = Query(default=None), db: Session = Depends(get_db), actor: Employees = None):
    codes = list(db.scalars(select(Employees.employee_code).where(Employees.is_active.is_(True))))
    return _overview(db, actor, work_date, codes)


@router.get("/overview")
@team_required(parameter="actor")
def get_management_overview(work_date: date | None = Query(default=None), db: Session = Depends(get_db), actor: Employees = None):
    return _overview(db, actor, work_date, visible_management_employee_codes(db, actor, team_only=True, include_peers=True))
