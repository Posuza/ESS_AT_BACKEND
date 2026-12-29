"""Read canonical scheduling configuration using existing HR/team authorization."""
from datetime import date
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.dependencies.hr import hr_required
from app.api.dependencies.team import team_required
from app.core import get_db
from app.core.table_registry import get_table
from app.models.employees import Employees
from app.api.endpoints.team_schedules import team_codes
from .common import Mode, access
from app.services.scheduling.schedule_resolver import shift_catalog_row

router = APIRouter()
Resource = Literal["employee-groups", "group-shifts", "calendar-items",
                   "employee-group-assignments", "emp-shift-adjustments"]
TABLES = {
    "employee-groups": "at_employee_group",
    "group-shifts": "at_group_shift",
    "calendar-items": "at_calendar_item",
    "employee-group-assignments": "at_employee_group_assignment",
    "emp-shift-adjustments": "at_emp_shift_adjustment",
}

def catalog_rows(db,resource,rows):
    if resource=="group-shifts":
        return [shift_catalog_row(row) for row in rows]
    if resource!="emp-shift-adjustments":
        return [dict(row) for row in rows]
    calendar=get_table(db,"at_calendar_item")
    codes={row[key] for row in rows for key in ("from_calendar_item_code","to_calendar_item_code") if row[key]}
    dates=dict(db.execute(select(calendar.c.calendar_item_code,calendar.c.work_date).where(
        calendar.c.calendar_item_code.in_(codes))).all()) if codes else {}
    return [{**{k:v for k,v in row.items() if k!="is_used"},
             "from_date":dates.get(row["from_calendar_item_code"]),
             "to_date":dates.get(row["to_calendar_item_code"])} for row in rows]


@router.get("/hr/catalog/{resource}")
@hr_required(parameter="actor")
def hr_list_catalog(resource: Resource,
                 employee_code: str | None = None,
                 employee_group_code: str | None = None,
                 start: date | None = None, end: date | None = None,
                 offset: int = Query(0, ge=0),
                 limit: int = Query(100, ge=1, le=1000),
                 db: Session = Depends(get_db), actor: Employees = None):
    mode = "hr"

    if mode == "team" and resource not in ("employee-group-assignments", "emp-shift-adjustments"):
        raise HTTPException(403, "Use scoped resolved schedules for team calendar")
    t = get_table(db, TABLES[resource])
    stmt = select(t)
    if resource in ("employee-group-assignments", "emp-shift-adjustments"):
        a = get_table(db, "at_employee_group_assignment")
        owner = t.c.employee_code if resource == "employee-group-assignments" else a.c.employee_code
        if resource == "emp-shift-adjustments":
            stmt = stmt.join(a, t.c.assignment_code == a.c.assignment_code)
        if mode == "team":
            stmt = stmt.where(owner.in_(team_codes(db, actor)))
        if employee_code is not None:
            stmt = stmt.where(owner == employee_code)
    if employee_group_code is not None and "employee_group_code" in t.c:
        stmt = stmt.where(t.c.employee_group_code == employee_group_code)
    if resource == "calendar-items":
        if start and end and start > end:
            raise HTTPException(422, "Invalid date range")
        if start:
            stmt = stmt.where(t.c.work_date >= start)
        if end:
            stmt = stmt.where(t.c.work_date <= end)
        stmt = stmt.order_by(t.c.work_date, t.c.calendar_item_code)
    else:
        stmt = stmt.order_by(*t.primary_key.columns)
    rows = db.execute(stmt.offset(offset).limit(limit)).mappings().all()
    return catalog_rows(db,resource,rows)


@router.get("/team/catalog/{resource}")
@team_required(parameter="actor")
def team_list_catalog(resource: Resource,
                 employee_code: str | None = None,
                 employee_group_code: str | None = None,
                 start: date | None = None, end: date | None = None,
                 offset: int = Query(0, ge=0),
                 limit: int = Query(100, ge=1, le=1000),
                 db: Session = Depends(get_db), actor: Employees = None):
    mode = "team"

    if mode == "team" and resource not in ("employee-group-assignments", "emp-shift-adjustments"):
        raise HTTPException(403, "Use scoped resolved schedules for team calendar")
    t = get_table(db, TABLES[resource])
    stmt = select(t)
    if resource in ("employee-group-assignments", "emp-shift-adjustments"):
        a = get_table(db, "at_employee_group_assignment")
        owner = t.c.employee_code if resource == "employee-group-assignments" else a.c.employee_code
        if resource == "emp-shift-adjustments":
            stmt = stmt.join(a, t.c.assignment_code == a.c.assignment_code)
        if mode == "team":
            stmt = stmt.where(owner.in_(team_codes(db, actor)))
        if employee_code is not None:
            stmt = stmt.where(owner == employee_code)
    if employee_group_code is not None and "employee_group_code" in t.c:
        stmt = stmt.where(t.c.employee_group_code == employee_group_code)
    if resource == "calendar-items":
        if start and end and start > end:
            raise HTTPException(422, "Invalid date range")
        if start:
            stmt = stmt.where(t.c.work_date >= start)
        if end:
            stmt = stmt.where(t.c.work_date <= end)
        stmt = stmt.order_by(t.c.work_date, t.c.calendar_item_code)
    else:
        stmt = stmt.order_by(*t.primary_key.columns)
    rows = db.execute(stmt.offset(offset).limit(limit)).mappings().all()
    return catalog_rows(db,resource,rows)
