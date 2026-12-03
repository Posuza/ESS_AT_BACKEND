"""Page authorized employees and aggregate attendance without loading punch/photo data."""
from datetime import date
from types import SimpleNamespace
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import aliased

from app.models.employees import Employees
from app.models.positions import Position
from app.models.shift import Shift
from app.models.site_location import SiteLocation
from app.models.time_record import TimeRecord
from app.schemas.work_readiness_list import ReadinessListQuery
from app.services.attendance_report_status import attendance_flags
from app.api.dependencies.authorization.management_scope import resolve_management_scope, visible_management_employee_codes
from app.services.work_readiness_list import employee_readiness_query, filter_employee_organization


class AttendanceSummaryQuery(ReadinessListQuery):
    status: Literal["", "RECORDED", "OPEN", "MISSING_CHECKIN", "MISSING_PUNCH", "UPCOMING", "OFF", "HOLIDAY", "WFH", "LATE", "EARLY", "MISSING_CHECKOUT", "ON_TIME"] = ""
    shift: str = ""
    location: str = ""
    grouping: Literal["none", "department", "division"] = "none"


def attendance_summary(db, actor, params, from_date: date, to_date: date, team_only=False):
    if from_date > to_date:
        raise HTTPException(422, "from_date must be on or before to_date")
    scope = resolve_management_scope(db, actor, team_only=team_only)
    if scope is None:
        raise HTTPException(403, "No management employee scope")
    employees = employee_readiness_query().outerjoin(Position, Position.position_id == Employees.position_id).add_columns(Position.position_name)
    if scope.kind != "ALL":
        employees = employees.where(Employees.employee_code.in_(visible_management_employee_codes(db, actor, team_only=team_only)))
    employees, options, effective = filter_employee_organization(db, employees, actor, params)
    allowed_codes = employees.order_by(None).with_only_columns(Employees.employee_code)
    checkin_site, checkout_site = aliased(SiteLocation), aliased(SiteLocation)
    checkin_name = func.coalesce(checkin_site.location_name, case((TimeRecord.checkin_location_type == "UNREGISTERED", "ไม่ระบุสถานที่")))
    checkout_name = func.coalesce(checkout_site.location_name, case((TimeRecord.checkout_location_type == "UNREGISTERED", "ไม่ระบุสถานที่")))
    punches = (select(TimeRecord.employee_code, TimeRecord.work_date)
               .outerjoin(Shift, Shift.shift_id == TimeRecord.shift_id)
               .outerjoin(checkin_site, checkin_site.location_id == TimeRecord.checkin_location_id)
               .outerjoin(checkout_site, checkout_site.location_id == TimeRecord.checkout_location_id)
               .where(TimeRecord.employee_code.in_(allowed_codes), TimeRecord.work_date >= from_date, TimeRecord.work_date <= to_date))
    options["shift"] = sorted(value for value in db.scalars(punches.with_only_columns(Shift.shift_name).distinct()) if value)
    sites = db.execute(punches.with_only_columns(checkin_name, checkout_name).distinct()).all()
    options["location"] = sorted({name for pair in sites for name in pair if name})
    if params.shift:
        punches = punches.where(Shift.shift_name == params.shift)
    if params.location:
        punches = punches.where(or_(checkin_name == params.location, checkout_name == params.location))
    has_checkin = func.nullif(TimeRecord.checkin, "").is_not(None)
    has_checkout = func.nullif(TimeRecord.checkout, "").is_not(None)
    basic_status = {
        "RECORDED": has_checkin & has_checkout,
        "OPEN": has_checkin & ~has_checkout,
        "MISSING_CHECKIN": ~has_checkin,
        "OFF": TimeRecord.time_record_id.is_(None),
        "HOLIDAY": TimeRecord.time_record_id.is_(None),
    }
    streamed_stats = None
    if params.status in basic_status:
        punches = punches.where(basic_status[params.status])
    elif params.status:
        # Timing flags use the same overnight/grace rules as individual reports.
        # Stream only classification columns in bounded batches, never photos or record objects.
        streamed_stats = {}
        flag_query = punches.add_columns(
            TimeRecord.checkin, TimeRecord.checkout, TimeRecord.planned_work_mode,
            Shift.shift_id, Shift.start_time, Shift.end_time, Shift.crosses_midnight,
            Shift.grace_in_minutes, Shift.grace_out_minutes,
        )
        for row in db.execute(flag_query.order_by(TimeRecord.employee_code, TimeRecord.work_date).execution_options(yield_per=500)).mappings():
            shift = SimpleNamespace(**row) if row["shift_id"] is not None else None
            flags, _, _ = attendance_flags(work_date=row["work_date"], shift=shift, checkin=row["checkin"], checkout=row["checkout"], work_mode=row["planned_work_mode"])
            if params.status not in flags:
                continue
            stats = streamed_stats.setdefault(row["employee_code"], {"count": 0, "days": 0, "last_date": None, "latest": row["work_date"]})
            stats["count"] += 1
            if stats["last_date"] != row["work_date"]:
                stats["days"] += 1
                stats["last_date"] = row["work_date"]
            stats["latest"] = max(stats["latest"], row["work_date"])
        employees = employees.where(Employees.employee_code.in_(list(streamed_stats)))
    if streamed_stats is None:
        aggregate = punches.with_only_columns(
            TimeRecord.employee_code, func.count().label("count"),
            func.count(func.distinct(TimeRecord.work_date)).label("days"), func.max(TimeRecord.work_date).label("latest"),
        ).group_by(TimeRecord.employee_code).subquery()
        employees = employees.outerjoin(aggregate, aggregate.c.employee_code == Employees.employee_code).add_columns(
            func.coalesce(aggregate.c.count, 0).label("count"), func.coalesce(aggregate.c.days, 0).label("days"), aggregate.c.latest,
        )
        if params.shift or params.location or params.status:
            employees = employees.where(aggregate.c.count > 0)
    if params.search.strip():
        name = func.lower(Employees.employee_code + " " + Employees.first_name + " " + Employees.last_name)
        employees = employees.where(name.contains(params.search.strip().lower(), autoescape=True))
    total = db.scalar(select(func.count()).select_from(employees.order_by(None).subquery())) or 0
    page = min(params.page, max(1, (total + params.page_size - 1) // params.page_size))
    order = []
    if params.grouping != "none":
        from app.models.departments import Department
        from app.models.divisions import Divisions
        order.append(Department.department_name if params.grouping == "department" else Divisions.division_name)
    rows = db.execute(employees.order_by(None).order_by(*order, Employees.employee_code).limit(params.page_size).offset((page - 1) * params.page_size)).mappings()
    items = []
    for row in rows:
        employee = dict(row)
        if streamed_stats is not None:
            stats = streamed_stats[row["employee_code"]]
            count, days, latest = stats["count"], stats["days"], stats["latest"]
        else:
            count, days, latest = employee.pop("count"), employee.pop("days"), employee.pop("latest")
        items.append({"employee": employee, "count": count, "days": days, "latest": latest.isoformat() if latest else ""})
    return {"items": items, "total": total, "page": page, "page_size": params.page_size, "filter_options": options, "effective_filters": effective}
