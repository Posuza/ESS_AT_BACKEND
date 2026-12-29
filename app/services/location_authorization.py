"""Independent authorization queries for the target schema.

All timestamps in this module are Bangkok-local naive datetimes, matching
the agreed business expiry convention. Callers must still enforce identity,
shift, time window, GPS capture and geofence checks. No log reads.
"""
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy import select
from app.core.table_registry import get_table

def now_bangkok():
    return datetime.now(ZoneInfo("Asia/Bangkok")).replace(tzinfo=None)

def regular_sites(db, employee_code):
    assignment = get_table(db, "at_location_assignment")
    site = get_table(db, "at_site_location")
    stmt = select(site).select_from(
        assignment.join(site, assignment.c.location_code == site.c.location_code)
    ).where(
        assignment.c.employee_code == employee_code,
        assignment.c.is_active == 1,
        site.c.is_active == 1,
    ).order_by(site.c.location_id)
    return [dict(row) for row in db.execute(stmt).mappings()]

def active_unassigned(db, employee_code, now=None):
    now = now if now is not None else now_bangkok()
    table = get_table(db, "at_unassigned_location")
    stmt = select(table).where(
        table.c.employee_code == employee_code,
        table.c.is_active == 1,
        table.c.effective_from <= now,
        table.c.effective_to >= now,
    ).order_by(table.c.effective_to.desc(), table.c.unassigned_location_code)
    return db.execute(stmt).mappings().first()

def authorization_status(record, now=None):
    now = now if now is not None else now_bangkok()
    if not record["is_active"]:
        return "CANCELLED"
    if record["effective_to"] < now:
        return "EXPIRED"
    if record["effective_from"] > now:
        return "UPCOMING"
    return "ACTIVE"

def can_edit_unassigned(record, now=None):
    return authorization_status(record, now) in ("ACTIVE", "UPCOMING")


def uses_direct_locations(db):
    return "employee_code" in get_table(db, "at_location_assignment").c

def require_outside_permission(db, employee_code):
    from fastapi import HTTPException
    from sqlalchemy import inspect
    if not uses_direct_locations(db) or not inspect(db.connection()).has_table("at_unassigned_location"):
        raise HTTPException(503, "Location authorization schema incomplete")
    grant = active_unassigned(db, employee_code)
    if grant is None:
        raise HTTPException(403, "Active outside-location authorization required")
    return grant


def punch_location_type(db, employee_code, planned_type, selected_location_id, *, explicit_selection=False):
    """A selected registered site stays registered; an explicit null selects a current grant."""
    from fastapi import HTTPException
    from sqlalchemy import inspect
    if not uses_direct_locations(db) or not inspect(db.connection()).has_table("at_unassigned_location"):
        raise HTTPException(503, "Location authorization schema incomplete")
    if selected_location_id is not None:
        if not any(s["location_id"] == selected_location_id for s in regular_sites(db, employee_code)):
            raise HTTPException(403, "Selected location is not assigned to employee")
        return "GROUP_ASSIGNMENT"
    if active_unassigned(db, employee_code) is not None:
        return "UNSPECIFIED"
    if explicit_selection:
        raise HTTPException(403, "Active outside-location authorization required")
    # Preserve automatic assigned-site selection for older callers omitting the field.
    if not regular_sites(db, employee_code):
        raise HTTPException(403, "No active location authorization")
    return "GROUP_ASSIGNMENT"


def direct_location_payloads(db, employee_code, work_date):
    """Read model only; actual punches recheck permission and GPS."""
    from sqlalchemy import inspect
    if not uses_direct_locations(db) or not inspect(db.connection()).has_table("at_unassigned_location"):
        return []
    from app.services.attendance_group_gate import permitted_group_sites, group_site_payload
    locations = [dict(group_site_payload(site),location_type="GROUP_ASSIGNMENT",
                      allowed_actions=["CHECKIN","CHECKOUT"])
                 for site in permitted_group_sites(db,employee_code,work_date)]
    grant = active_unassigned(db, employee_code)
    if grant is not None:
        locations.append(dict(location_type="UNSPECIFIED",location_id=None,
                     location_name="ลงเวลาได้ทุกพื้นที่ (ชั่วคราว)",latitude=None,longitude=None,
                     radius_meter=None,grace_meter=None,allowed_actions=["CHECKIN","CHECKOUT"],
                     temporary_permission=dict(
                         code=grant["unassigned_location_code"],
                         reason=grant["reason"],
                         effective_from=grant["effective_from"].isoformat(),
                         effective_to=grant["effective_to"].isoformat(),
                     )))
    return locations
