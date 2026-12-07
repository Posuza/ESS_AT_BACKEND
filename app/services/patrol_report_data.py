from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, load_only

from app.models.checkpoint_assignment import CheckpointAssignment
from app.models.checkpoint_schedule_item import CheckpointScheduleItem
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.employees import Employees
from app.models.positions import Position
from app.models.route import Route
from app.models.route_site_location import RouteSiteLocation
from app.models.shift import Shift
from app.models.site_location import SiteLocation
from app.models.time_record import TimeRecord
from app.schemas.patrol_report import (
    PatrolDepartmentOption,
    PatrolDivisionOption,
    PatrolEmployeeOption,
    PatrolLocationOption,
    PatrolReportFilterOptionsResponse,
    PatrolRouteOption,
)

PlanMode = Literal["planned", "outside_plan"]


def _datetime_from_punch(workday: date, clock: str | None, *, overnight: bool = False) -> datetime | None:
    if not clock:
        return None
    try:
        return datetime.fromisoformat(clock.strip())
    except ValueError:
        try:
            parsed = time.fromisoformat(clock.strip())
        except ValueError:
            return None
    result = datetime.combine(workday, parsed)
    return result + timedelta(days=1) if overnight else result


def _read_images(db: Session, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        row["checkin_image_url"] = row.pop("legacy_checkin_image", None)
        row["checkout_image_url"] = row.pop("legacy_checkout_image", None)


def fetch_patrol_rows(
    db: Session,
    *,
    plan_mode: PlanMode,
    report_start: date,
    report_end: date,
    shift_id: int | None = None,
    department_id: int | None = None,
    division_id: int | None = None,
    route_id: int | None = None,
    location_id: int | None = None,
    employee_code: str | None = None,
    status_filter: str | None = None,
    keyword: str | None = None,
    include_images: bool = True,
) -> list[dict[str, Any]]:
    if plan_mode == "planned":
        return _planned_rows(
            db, report_start, report_end, shift_id, department_id, division_id,
            route_id, location_id, employee_code, status_filter, keyword, include_images,
        )
    return _outside_plan_rows(
        db, report_start, report_end, shift_id, department_id, division_id,
        route_id, location_id, employee_code, status_filter, keyword, include_images,
    )


def _planned_rows(
    db: Session,
    report_start: date,
    report_end: date,
    shift_id: int | None,
    department_id: int | None,
    division_id: int | None,
    route_id: int | None,
    location_id: int | None,
    employee_code: str | None,
    status_filter: str | None,
    keyword: str | None,
    include_images: bool,
) -> list[dict[str, Any]]:
    assignee_code = func.coalesce(
        TimeRecord.employee_code, CheckpointAssignment.started_by,
        CheckpointAssignment.completed_by,
    )
    query = (
        select(
            CheckpointAssignment, CheckpointScheduleItem, RouteSiteLocation,
            SiteLocation, Route, Divisions, Department, Shift,
            TimeRecord, Employees, Position,
        )
        .join(CheckpointScheduleItem, CheckpointScheduleItem.schedule_item_id == CheckpointAssignment.schedule_item_id)
        .join(RouteSiteLocation, RouteSiteLocation.route_site_location_id == CheckpointScheduleItem.route_site_location_id)
        .join(SiteLocation, SiteLocation.location_id == RouteSiteLocation.location_id)
        .join(Route, Route.route_id == RouteSiteLocation.routes_id)
        .join(Divisions, Divisions.division_id == Route.division_id)
        .join(Department, Department.department_id == Divisions.department_id)
        .join(Shift, Shift.shift_id == CheckpointScheduleItem.shift_id)
        .outerjoin(TimeRecord, TimeRecord.time_record_id == CheckpointAssignment.time_record_id)
        .outerjoin(Employees, Employees.employee_code == assignee_code)
        .outerjoin(Position, Position.position_id == Employees.position_id)
        .where(
            CheckpointAssignment.work_date.between(report_start, report_end),
            CheckpointAssignment.is_active.is_(True),
            CheckpointAssignment.mark_flag.is_(False),
        )
        .options(load_only(Shift.shift_id, Shift.shift_name, Shift.crosses_midnight))
        .order_by(
            CheckpointAssignment.work_date.desc(), Shift.shift_id,
            CheckpointAssignment.assignment_id,
        )
    )
    if shift_id is not None:
        query = query.where(Shift.shift_id == shift_id)
    if department_id is not None:
        query = query.where(Department.department_id == department_id)
    if division_id is not None:
        query = query.where(Divisions.division_id == division_id)
    if route_id is not None:
        query = query.where(Route.route_id == route_id)
    if location_id is not None:
        query = query.where(SiteLocation.location_id == location_id)
    if employee_code:
        query = query.where(assignee_code == employee_code)
    if status_filter in {"completed", "in_progress", "pending"}:
        query = query.where(CheckpointAssignment.assignment_status == status_filter)
    elif status_filter == "pending_reserved":
        query = query.where(
            CheckpointAssignment.assignment_status == "pending",
            CheckpointAssignment.reserved_by.is_not(None),
        )
    elif status_filter == "pending_takeover":
        query = query.where(
            CheckpointAssignment.assignment_status == "pending",
            CheckpointAssignment.parent_assignment_id.is_not(None),
            CheckpointAssignment.schedule_rule_run_id.is_not(None),
            CheckpointAssignment.recheck_reason.is_(None),
        )
    if keyword:
        pattern = f"%{keyword.strip()}%"
        query = query.where(or_(SiteLocation.contract_code.like(pattern), SiteLocation.location_name.like(pattern)))

    results: list[dict[str, Any]] = []
    for assignment, item, mapping, location, route, division, department, shift, record, employee, position in db.execute(query):
        workday = assignment.work_date
        started_at = assignment.started_at
        completed_at = assignment.completed_at
        results.append({
            "contract_code": location.contract_code,
            "location_name": location.location_name,
            "department_name": department.department_name,
            "division_name": division.division_name,
            "route_name": route.route_name,
            "shift_name_th": shift.shift_name,
            "assignment_status": assignment.assignment_status,
            "work_date": workday,
            "workday": workday,
            "started_at": started_at,
            "completed_at": completed_at,
            "started_datetime": started_at,
            "completed_datetime": completed_at,
            "assignment_started_at": started_at,
            "assignment_completed_at": completed_at,
            "assignment_id": assignment.assignment_id,
            "parent_assignment_id": assignment.parent_assignment_id,
            "schedule_rule_run_id": assignment.schedule_rule_run_id,
            "recheck_reason": assignment.recheck_reason,
            "reserved_by": assignment.reserved_by,
            "reserved_at": assignment.reserved_at,
            "takeover_by": assignment.updated_by if assignment.parent_assignment_id else None,
            "time_record_id": record.time_record_id if record else None,
            "employee_code": employee.employee_code if employee else None,
            "operator_first_name": employee.first_name if employee else None,
            "operator_last_name": employee.last_name if employee else None,
            "first_name": employee.first_name if employee else None,
            "last_name": employee.last_name if employee else None,
            "position_name": position.position_name if position else None,
            "effective_from": mapping.effective_from,
            "by_contract": location.by_contract,
            "plan_day": item.plan_day,
            "department_id": department.department_id,
            "division_id": division.division_id,
            "route_id": route.route_id,
            "location_id": location.location_id,
            "shift_id": shift.shift_id,
            "contact_detail": None,
            "call_status": None,
            "call_note": None,
            "legacy_checkin_image": record.images_checkin_1 or record.images_checkin_2 if record else None,
            "legacy_checkout_image": record.images_checkout_1 or record.images_checkout_2 if record else None,
        })
    if include_images:
        _read_images(db, results)
    return results


def _outside_plan_rows(
    db: Session,
    report_start: date,
    report_end: date,
    shift_id: int | None,
    department_id: int | None,
    division_id: int | None,
    route_id: int | None,
    location_id: int | None,
    employee_code: str | None,
    status_filter: str | None,
    keyword: str | None,
    include_images: bool,
) -> list[dict[str, Any]]:
    selected_location_id = func.coalesce(TimeRecord.checkin_location_id, TimeRecord.checkout_location_id)
    matching_assignment = select(CheckpointAssignment.assignment_id).where(
        CheckpointAssignment.time_record_id == TimeRecord.time_record_id
    ).exists()
    first_mapping_id = select(func.min(RouteSiteLocation.route_site_location_id)).join(
        Route, Route.route_id == RouteSiteLocation.routes_id,
    ).where(
        RouteSiteLocation.location_id == selected_location_id,
        RouteSiteLocation.is_active.is_(True),
        RouteSiteLocation.mark_flag.is_(False),
        Route.division_id == Employees.division_id,
        RouteSiteLocation.routes_id == Employees.routes_id,
    ).correlate(TimeRecord, Employees).scalar_subquery()
    query = (
        select(TimeRecord, Employees, Position, Shift, SiteLocation, RouteSiteLocation, Route, Divisions, Department)
        .join(Employees, Employees.employee_code == TimeRecord.employee_code)
        .outerjoin(Position, Position.position_id == Employees.position_id)
        .outerjoin(Shift, Shift.shift_id == TimeRecord.shift_id)
        .outerjoin(SiteLocation, SiteLocation.location_id == selected_location_id)
        .outerjoin(RouteSiteLocation, RouteSiteLocation.route_site_location_id == first_mapping_id)
        .outerjoin(Route, Route.route_id == RouteSiteLocation.routes_id)
        .outerjoin(Divisions, Divisions.division_id == Employees.division_id)
        .outerjoin(Department, Department.department_id == Employees.department_id)
        .where(
            TimeRecord.is_void == 0,
            TimeRecord.work_date.between(report_start, report_end),
            or_(TimeRecord.checkin.is_not(None), TimeRecord.checkout.is_not(None)),
            ~matching_assignment,
            RouteSiteLocation.route_site_location_id.is_not(None),
        )
        .options(load_only(Shift.shift_id, Shift.shift_name, Shift.crosses_midnight))
        .order_by(TimeRecord.work_date.desc(), TimeRecord.time_record_id)
    )
    if shift_id is not None:
        query = query.where(Shift.shift_id == shift_id)
    if department_id is not None:
        query = query.where(Department.department_id == department_id)
    if division_id is not None:
        query = query.where(Divisions.division_id == division_id)
    if route_id is not None:
        query = query.where(Route.route_id == route_id)
    if location_id is not None:
        query = query.where(SiteLocation.location_id == location_id)
    if employee_code:
        query = query.where(TimeRecord.employee_code == employee_code)
    if status_filter in {"pending", "pending_reserved", "pending_takeover"}:
        return []
    if status_filter == "completed":
        query = query.where(TimeRecord.checkout.is_not(None))
    elif status_filter == "in_progress":
        query = query.where(TimeRecord.checkout.is_(None))
    if keyword:
        pattern = f"%{keyword.strip()}%"
        query = query.where(or_(
            SiteLocation.contract_code.like(pattern), SiteLocation.location_name.like(pattern),
            Employees.employee_code.like(pattern), Employees.first_name.like(pattern),
            Employees.last_name.like(pattern), Position.position_name.like(pattern),
        ))

    results: list[dict[str, Any]] = []
    for record, employee, position, shift, location, mapping, route, division, department in db.execute(query):
        workday = record.work_date
        start = _datetime_from_punch(workday, record.checkin)
        overnight = bool(
            shift and shift.crosses_midnight and record.checkout
            and (not record.checkin or record.checkout < record.checkin)
        )
        end = _datetime_from_punch(workday, record.checkout, overnight=overnight)
        results.append({
            "contract_code": location.contract_code if location else "-",
            "location_name": location.location_name if location else "-",
            "department_name": department.department_name if department else None,
            "division_name": division.division_name if division else None,
            "route_name": route.route_name if route else None,
            "shift_name_th": shift.shift_name if shift else "-",
            "assignment_status": "completed" if record.checkout else "in_progress",
            "work_date": workday,
            "workday": workday,
            "started_at": record.checkin,
            "completed_at": record.checkout,
            "started_datetime": start,
            "completed_datetime": end,
            "time_record_id": record.time_record_id,
            "employee_code": employee.employee_code,
            "operator_first_name": employee.first_name,
            "operator_last_name": employee.last_name,
            "first_name": employee.first_name,
            "last_name": employee.last_name,
            "position_name": position.position_name if position else None,
            "effective_from": None,
            "by_contract": None,
            "plan_day": None,
            "department_id": department.department_id if department else None,
            "division_id": division.division_id if division else None,
            "route_id": route.route_id if route else None,
            "location_id": location.location_id if location else None,
            "shift_id": shift.shift_id if shift else None,
            "contact_detail": None,
            "call_status": None,
            "call_note": None,
            "legacy_checkin_image": record.images_checkin_1 or record.images_checkin_2,
            "legacy_checkout_image": record.images_checkout_1 or record.images_checkout_2,
        })
    if include_images:
        _read_images(db, results)
    return results


def get_filter_options(db: Session) -> PatrolReportFilterOptionsResponse:
    departments = [
        PatrolDepartmentOption(departmentId=row.department_id, departmentName=row.department_name)
        for row in db.scalars(select(Department).where(Department.is_active.is_(True)).order_by(Department.department_id))
    ]
    divisions = [
        PatrolDivisionOption(
            divisionId=row.division_id, divisionName=row.division_name,
            departmentId=row.department_id,
        )
        for row in db.scalars(select(Divisions).where(Divisions.is_active.is_(True)).order_by(Divisions.division_id))
    ]
    route_rows = db.execute(
        select(Route.route_id, Route.route_name, Divisions.department_id, Divisions.division_id)
        .join(RouteSiteLocation, RouteSiteLocation.routes_id == Route.route_id)
        .join(Divisions, Divisions.division_id == Route.division_id)
        .where(
            Route.is_active.is_(True), RouteSiteLocation.is_active.is_(True),
            RouteSiteLocation.mark_flag.is_(False), Divisions.is_active.is_(True),
        )
        .distinct()
        .order_by(Divisions.department_id, Divisions.division_id, Route.route_id)
    ).all()
    routes = [
        PatrolRouteOption(
            routeId=row.route_id, routeName=row.route_name,
            departmentId=row.department_id, divisionId=row.division_id,
        )
        for row in route_rows
    ]
    location_rows = db.execute(
        select(
            SiteLocation.location_id, SiteLocation.contract_code, SiteLocation.location_name,
            Route.route_id, Divisions.department_id, Divisions.division_id,
        )
        .join(RouteSiteLocation, RouteSiteLocation.location_id == SiteLocation.location_id)
        .join(Route, Route.route_id == RouteSiteLocation.routes_id)
        .join(Divisions, Divisions.division_id == Route.division_id)
        .where(
            SiteLocation.is_active.is_(True),
            RouteSiteLocation.is_active.is_(True), RouteSiteLocation.mark_flag.is_(False),
        )
        .distinct()
        .order_by(Divisions.department_id, Divisions.division_id, Route.route_id, SiteLocation.contract_code)
    ).all()
    locations = [
        PatrolLocationOption(
            locationId=row.location_id, contractCode=row.contract_code,
            locationName=row.location_name, routeId=row.route_id,
            departmentId=row.department_id, divisionId=row.division_id,
        )
        for row in location_rows
    ]
    patrol_record_ids = select(TimeRecord.employee_code).join(
        Employees, Employees.employee_code == TimeRecord.employee_code,
    ).join(
        RouteSiteLocation,
        and_(
            RouteSiteLocation.location_id == func.coalesce(
                TimeRecord.checkin_location_id, TimeRecord.checkout_location_id,
            ),
            RouteSiteLocation.is_active.is_(True),
            RouteSiteLocation.mark_flag.is_(False),
            RouteSiteLocation.routes_id == Employees.routes_id,
        ),
    ).join(
        Route,
        and_(Route.route_id == RouteSiteLocation.routes_id, Route.division_id == Employees.division_id),
    ).where(TimeRecord.is_void == 0, ~select(CheckpointAssignment.assignment_id).where(
        CheckpointAssignment.time_record_id == TimeRecord.time_record_id,
    ).exists())
    planned_employee_ids = select(CheckpointAssignment.started_by).where(
        CheckpointAssignment.started_by.is_not(None),
    )
    employee_rows = db.execute(
        select(Employees.employee_code, Employees.first_name, Employees.last_name, Position.position_name)
        .outerjoin(Position, Position.position_id == Employees.position_id)
        .where(or_(
            Employees.employee_code.in_(patrol_record_ids),
            Employees.employee_code.in_(planned_employee_ids),
        ))
        .distinct()
        .order_by(Employees.employee_code)
    ).all()
    employees = [
        PatrolEmployeeOption(
            employeeCode=row.employee_code,
            employeeName=f"{row.first_name} {row.last_name}".strip(),
            positionName=row.position_name,
        )
        for row in employee_rows
    ]
    return PatrolReportFilterOptionsResponse(
        departments=departments, divisions=divisions,
        routes=routes, locations=locations, employees=employees,
    )
