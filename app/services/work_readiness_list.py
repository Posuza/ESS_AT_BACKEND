"""Build readiness rows from an already-authorized employee list."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.employees import Employees
from app.models.fields import Field
from app.models.positions import Position
from app.models.route import Route
from app.models.shift import Shift
from app.models.site_location import SiteLocation
from app.models.time_record import TimeRecord
from app.models.work_readiness import WorkReadiness
from app.models.zone import Zone
from app.services.work_readiness import BANGKOK, bangkok_now, _work_date


def organization_id(value: object) -> int | None:
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip().isdecimal():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


def employee_readiness_query():
    return (
        select(
            Employees.employee_code, Employees.first_name, Employees.last_name,
            Employees.field_id, Employees.department_id, Employees.division_id,
            Field.field_name, Department.department_name, Divisions.division_name,
            Zone.zone_name, Route.route_name,
        )
        .outerjoin(Field, Field.field_id == Employees.field_id)
        .outerjoin(Department, Department.department_id == Employees.department_id)
        .outerjoin(Divisions, Divisions.division_id == Employees.division_id)
        .outerjoin(Route, Route.route_id == Employees.routes_id)
        .outerjoin(Zone, Zone.zone_id == Route.zone_id)
        .where(Employees.is_active.is_(True))
        .order_by(Employees.employee_code)
    )


def peer_employee_query(db: Session, actor: Employees, *, only_actor: bool = False):
    """Scope the query before selecting any employee rows."""
    stmt = employee_readiness_query()
    field_id = organization_id(actor.field_id)
    department_id = organization_id(actor.department_id)
    division_id = organization_id(actor.division_id)
    if only_actor or field_id is None:
        stmt = stmt.where(Employees.employee_code == actor.employee_code)
    else:
        stmt = stmt.where(Employees.field_id == field_id)
        if department_id is not None:
            stmt = stmt.where(Employees.department_id == department_id)
        if division_id is not None:
            stmt = stmt.where(Employees.division_id == division_id)
        route = db.get(Route, actor.routes_id) if actor.routes_id is not None else None
        zone_id = organization_id(route.zone_id) if route is not None else None
        if zone_id is not None:
            stmt = stmt.where(Route.zone_id == zone_id)
    return stmt


def visible_peers(db: Session, actor: Employees, *, only_actor: bool = False) -> list[dict]:
    return [dict(row) for row in db.execute(peer_employee_query(db, actor, only_actor=only_actor)).mappings()]


def build_readiness_list(db: Session, visible: list[dict], *, work_date: date | None = None) -> dict:
    now = bangkok_now()
    codes = [employee["employee_code"] for employee in visible]
    position_names = dict(db.execute(
        select(Employees.employee_code, Position.position_name)
        .outerjoin(Position, Position.position_id == Employees.position_id)
        .where(Employees.employee_code.in_(codes))
    ).all()) if codes else {}
    ready_rows = {}
    if codes:
        dates = [work_date] if work_date is not None else [now.date(), now.date() - timedelta(days=1)]
        effective_dates = {code: work_date if work_date is not None else _work_date(db, code, now.replace(tzinfo=None)) for code in codes}
        all_rows = db.scalars(
            select(WorkReadiness).where(
                WorkReadiness.employee_code.in_(codes),
                WorkReadiness.work_date.in_(dates),
            ).order_by(func.length(WorkReadiness.readiness_id).desc(), WorkReadiness.readiness_id.desc())
        )
        for row in all_rows:
            if row.work_date == effective_dates[row.employee_code]:
                ready_rows.setdefault(row.employee_code, row)

    def ready_at(value: datetime | None) -> str | None:
        return value.replace(tzinfo=BANGKOK).isoformat(timespec="seconds") if value else None

    return {
        "as_of": now.isoformat(timespec="seconds"),
        "employees": [{
            "employee_code": employee["employee_code"],
            "first_name": employee["first_name"],
            "last_name": employee["last_name"],
            "field_id": organization_id(employee["field_id"]),
            "department_id": organization_id(employee["department_id"]),
            "division_id": organization_id(employee["division_id"]),
            "field_name": employee["field_name"],
            "department_name": employee["department_name"],
            "division_name": employee["division_name"],
            "zone_name": employee["zone_name"],
            "route_name": employee["route_name"],
            "position_name": position_names.get(employee["employee_code"]),
            "ready": employee["employee_code"] in ready_rows and ready_rows[employee["employee_code"]].status == "READY",
            "status": ready_rows[employee["employee_code"]].status if employee["employee_code"] in ready_rows else "NONE",
            "remark": ready_rows[employee["employee_code"]].remark if employee["employee_code"] in ready_rows else None,
            "created_at": ready_at(
                ready_rows[employee["employee_code"]].created_at
            ) if employee["employee_code"] in ready_rows else None,
            "updated_at": ready_at(
                ready_rows[employee["employee_code"]].updated_at
            ) if employee["employee_code"] in ready_rows else None,
            "ready_at": ready_at(ready_rows[employee["employee_code"]].created_at)
            if employee["employee_code"] in ready_rows and ready_rows[employee["employee_code"]].status == "READY" else None,
        } for employee in visible],
    }



def filter_employee_organization(db, query, actor, params):
    fields = (("field_name", Field.field_name), ("department_name", Department.department_name),
              ("division_name", Divisions.division_name), ("route_name", Route.route_name))
    options = {}
    effective = {}
    own_department = db.get(Department, actor.department_id) if params.prefer_own_department else None
    own_field = db.get(Field, actor.field_id) if params.prefer_own_department else None
    for key, column in fields:
        values = sorted(value for value in db.scalars(query.order_by(None).with_only_columns(column).distinct()) if value)
        options[key] = values
        requested = getattr(params, key)
        if requested is None and key == "field_name" and own_field:
            requested = own_field.field_name
        if requested is None and key == "department_name" and own_department:
            requested = own_department.department_name
        # A single named option does not mean every authorized employee
        # belongs to it: parent leaders can have unassigned child IDs.
        choice = requested if requested in values else None
        if choice:
            effective[key] = choice
            query = query.where(column == choice)
    return query, options, effective


def build_readiness_page(db: Session, query, actor: Employees, params, *, work_date: date | None = None) -> dict:
    """Filter/count in SQL; hydrate readiness only for the requested employee page."""
    query, options, effective = filter_employee_organization(db, query, actor, params)
    search = params.search.strip().lower()
    if search:
        name = func.lower(Employees.employee_code + " " + Employees.first_name + " " + Employees.last_name)
        query = query.where(name.contains(search, autoescape=True))
    if params.status != "all":
        effective_date = work_date
        if effective_date is None:
            # Legacy callers may omit the date; preserve overnight work dates.
            now = bangkok_now().replace(tzinfo=None)
            groups = {}
            codes = db.scalars(query.order_by(None).with_only_columns(Employees.employee_code)).all()
            for code in codes:
                groups.setdefault(_work_date(db, code, now), []).append(code)
            effective_date = case(*[(WorkReadiness.employee_code.in_(codes), day) for day, codes in groups.items()], else_=now.date()) if groups else now.date()
        latest = (select(WorkReadiness.status)
                  .where(WorkReadiness.employee_code == Employees.employee_code, WorkReadiness.work_date == effective_date)
                  .order_by(func.length(WorkReadiness.readiness_id).desc(), WorkReadiness.readiness_id.desc()).limit(1).correlate(Employees).scalar_subquery())
        query = query.where(func.coalesce(latest, "NONE") == {"ready": "READY", "not_ready": "NOT_READY", "none": "NONE"}[params.status])
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    page = min(params.page, max(1, (total + params.page_size - 1) // params.page_size))
    rows = db.execute(query.order_by(None).order_by(
        case((Employees.employee_code == actor.employee_code, 0), else_=1), Employees.employee_code,
    ).limit(params.page_size).offset((page - 1) * params.page_size)).mappings().all()
    report = build_readiness_list(db, [dict(row) for row in rows], work_date=work_date)
    return {**report, "total": total, "page": page, "page_size": params.page_size,
            "filter_options": options, "effective_filters": effective}

def build_readiness_day_detail(db: Session, employee_code: str, work_date: date, *, attendance_access: bool) -> dict:
    readiness_rows = db.scalars(
        select(WorkReadiness)
        .where(WorkReadiness.employee_code == employee_code, WorkReadiness.work_date == work_date)
        .order_by(func.length(WorkReadiness.readiness_id).desc(), WorkReadiness.readiness_id.desc())
    ).all()
    attendance_rows = db.scalars(
        select(TimeRecord)
        .where(TimeRecord.is_void == 0, TimeRecord.employee_code == employee_code, TimeRecord.work_date == work_date)
        .order_by(func.length(TimeRecord.time_record_id).desc(), TimeRecord.time_record_id.desc())
    ).all() if attendance_access else []

    def location_details(location_id: int | None, location_type: str | None, action: str) -> dict:
        location = db.get(SiteLocation, location_id) if location_id is not None else None
        return {
            "location_id": location.location_id if location else None,
            "location_type": "SPECIFIED" if location else "UNSPECIFIED",
            "location_name": location.location_name if location else "สถานที่นอกระบบ" if location_type == "UNSPECIFIED" else "ไม่ระบุสถานที่",
            "latitude": float(location.latitude) if location else None,
            "longitude": float(location.longitude) if location else None,
            "radius_meter": location.radius_meter if location else None,
            "grace_meter": location.grace_meter if location else None,
            "location_detail": location.location_detail if location else None,
            "allowed_actions": [action],
        }

    # Query checkout history only after the caller has granted attendance access.
    # Group by the actual parent time_record_id, never by latest checkout alone.
    checkout_logs_by_parent: dict[int, list] = {}
    if attendance_rows:
        from app.models.time_checkout import TimeCheckout

        parent_ids = [row.time_record_id for row in attendance_rows]
        checkout_logs = db.scalars(
            select(TimeCheckout)
            .where(TimeCheckout.time_record_id.in_(parent_ids))
            .order_by(TimeCheckout.checkout.asc(), TimeCheckout.id.asc())
        ).all()
        for log in checkout_logs:
            checkout_logs_by_parent.setdefault(log.time_record_id, []).append(log)

    def checkout_event(log) -> dict:
        location = location_details(log.checkout_location_id, log.checkout_location_type, "CHECKOUT")
        return {
            "id": log.id,
            "checkout": log.checkout,
            "checkout_location_name": location["location_name"],
            "checkout_location": location,
            "checkout_lat": float(log.checkout_lat) if log.checkout_lat is not None else None,
            "checkout_lng": float(log.checkout_lng) if log.checkout_lng is not None else None,
            "checkout_remark": log.checkout_remark,
            "image_path": log.image_path,
        }

    def attendance_record(row: TimeRecord) -> dict:
        shift = db.get(Shift, row.shift_id) if row.shift_id is not None else None
        checkin_location = location_details(row.checkin_location_id, row.checkin_location_type, "CHECKIN")
        checkout_location = location_details(row.checkout_location_id, row.checkout_location_type, "CHECKOUT")
        return {
            "time_record_id": row.time_record_id,
            "shift_name": shift.shift_name if shift else None,
            "scheduled_start": row.planned_start_at.strftime("%H:%M") if row.planned_start_at else shift.start_time.strftime("%H:%M") if shift else None,
            "scheduled_end": row.planned_end_at.strftime("%H:%M") if row.planned_end_at else shift.end_time.strftime("%H:%M") if shift else None,
            "checkin": row.checkin,
            "checkout": row.checkout,
            "checkin_location_name": checkin_location["location_name"] if row.checkin else None,
            "checkout_location_name": checkout_location["location_name"] if row.checkout else None,
            "checkin_location": checkin_location,
            "checkout_location": checkout_location,
            "checkin_lat": float(row.checkin_lat) if row.checkin_lat is not None else None,
            "checkin_lng": float(row.checkin_lng) if row.checkin_lng is not None else None,
            "checkout_lat": float(row.checkout_lat) if row.checkout_lat is not None else None,
            "checkout_lng": float(row.checkout_lng) if row.checkout_lng is not None else None,
            "checkin_remark": row.checkin_remark,
            "checkout_remark": row.checkout_remark,
            "checkin_image": row.images_checkin_1 or row.images_checkin_2,
            "checkout_image": row.images_checkout_1 or row.images_checkout_2,
            "checkout_events": [checkout_event(log) for log in checkout_logs_by_parent.get(row.time_record_id, [])],
        }

    return {
        "employee_code": employee_code,
        "work_date": work_date.isoformat(),
        "attendance_access": attendance_access,
        "readiness_events": [
            {
                "readiness_id": row.readiness_id,
                "status": row.status,
                "remark": row.remark,
                "submitted_at": (row.updated_at or row.created_at).replace(tzinfo=BANGKOK).isoformat(timespec="seconds"),
            }
            for row in readiness_rows
        ],
        "attendance_records": [attendance_record(row) for row in attendance_rows],
    }
