"""Scheduling tools limited to a manager's visible employees and owned templates."""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_employee
from app.api.endpoints import attendance_schedules as scheduling
from app.api.endpoints.hr_governance import _audit
from app.api.endpoints.hr_workspace import workspace as hr_workspace
from app.core import get_db
from app.models.attendance_schedule import AttendanceSchedule, AttendanceScheduleAssignment, AttendanceScheduleItem, AttendanceScheduleOverride
from app.models.employees import Employees
from app.models.shift import Shift
from app.schemas.shift import ShiftCreate, ShiftUpdate
from app.services.management_scope import resolve_management_scope, visible_management_employee_codes
from app.services.shift import ShiftService

router = APIRouter(prefix="/team-schedules", tags=["team_schedules"])


def require_team_manager(db: Session = Depends(get_db), actor: Employees = Depends(get_current_employee)) -> Employees:
    if resolve_management_scope(db, actor) is None:
        raise HTTPException(status_code=403, detail="Team management access required")
    return actor


def team_codes(db: Session, actor: Employees) -> set[str]:
    return {*visible_management_employee_codes(db, actor), actor.employee_code}


def check_assignment(db: Session, actor: Employees, assignment_id: int) -> AttendanceScheduleAssignment:
    assignment = db.get(AttendanceScheduleAssignment, assignment_id)
    if assignment is None:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if assignment.target_scope != "EMPLOYEE" or assignment.target_id not in team_codes(db, actor):
        raise HTTPException(status_code=403, detail="Assignment is outside your team")
    return assignment


def check_schedule(db: Session, actor: Employees, schedule_id: int) -> AttendanceSchedule:
    schedule = db.get(AttendanceSchedule, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    if schedule.created_by != actor.employee_code:
        raise HTTPException(status_code=403, detail="Only schedules you created can be edited")
    assignments = db.scalars(select(AttendanceScheduleAssignment).where(
        AttendanceScheduleAssignment.schedule_id == schedule_id,
        AttendanceScheduleAssignment.is_active.is_(True),
    )).all()
    if any(a.target_scope != "EMPLOYEE" or a.target_id not in team_codes(db, actor) for a in assignments):
        raise HTTPException(status_code=403, detail="Schedule is also used outside your team")
    return schedule


def check_shift(db: Session, actor: Employees, shift_id: int) -> Shift:
    shift = db.get(Shift, shift_id)
    if shift is None:
        raise HTTPException(status_code=404, detail="Shift not found")
    if shift.created_by != actor.employee_code:
        raise HTTPException(status_code=403, detail="Only shifts you created can be edited")
    schedule_ids = db.scalars(select(AttendanceScheduleItem.schedule_id).where(
        AttendanceScheduleItem.shift_id == shift_id, AttendanceScheduleItem.is_current.is_(True),
    )).all()
    for schedule_id in set(schedule_ids):
        check_schedule(db, actor, schedule_id)
    override_assignments = db.scalars(select(AttendanceScheduleOverride.schedule_assign_id).where(
        AttendanceScheduleOverride.shift_id == shift_id,
        AttendanceScheduleOverride.is_active.is_(True),
    )).all()
    for assignment_id in set(override_assignments):
        check_assignment(db, actor, assignment_id)
    return shift


@router.get("/workspace")
def team_workspace(db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)) -> dict:
    data = hr_workspace(db=db, _actor=actor)
    codes = team_codes(db, actor)
    assignments = [a for a in data["assignments"] if a["scope"] == "EMPLOYEE" and a["target_id"] in codes]
    assignment_ids = {a["id"] for a in assignments}
    return {
        "employees": [e for e in data["employees"] if e["employee_code"] in codes],
        "fields": [], "departments": [], "divisions": [], "positions": [],
        "shifts": data["shifts"],
        "schedules": [s for s in data["schedules"] if s["created_by"] == actor.employee_code or any(a["schedule_id"] == s["id"] for a in assignments)],
        "assignments": assignments,
        "overrides": [o for o in data["overrides"] if o["schedule_assign_id"] in assignment_ids],
        "locations": [location for location in data["locations"] if location["is_active"]],
        "policies": [],
    }


@router.post("/shifts", status_code=status.HTTP_201_CREATED)
def create_shift(payload: ShiftCreate, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    return ShiftService.create_shift(db=db, payload=payload.model_copy(update={"created_by": actor.employee_code}))


@router.patch("/shifts/{shift_id}")
def update_shift(shift_id: int, payload: ShiftUpdate, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    check_shift(db, actor, shift_id)
    return ShiftService.update_shift(db=db, shift_id=shift_id, payload=payload.model_copy(update={"updated_by": actor.employee_code}))


def create_schedule(payload: scheduling.ScheduleInput, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    return scheduling.create_schedule(payload, db=db, admin=actor)


def update_schedule_design(schedule_id: int, payload: scheduling.ScheduleDesignUpdate, request: Request,
                           db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    schedule = check_schedule(db, actor, schedule_id)
    return scheduling.save_schedule_design(db, actor, request, schedule, payload, team=True)


def update_item(item_id: int, payload: scheduling.ScheduleItemInput, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    item = db.get(AttendanceScheduleItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Schedule item not found")
    check_schedule(db, actor, item.schedule_id)
    return scheduling.update_schedule_item(item_id, payload, db=db, admin=actor)


def add_item(schedule_id: int, payload: scheduling.ScheduleItemInput, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    check_schedule(db, actor, schedule_id)
    return scheduling.add_schedule_item(schedule_id, payload, db=db, admin=actor)


def delete_item(item_id: int, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    item = db.get(AttendanceScheduleItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Schedule item not found")
    check_schedule(db, actor, item.schedule_id)
    return scheduling.retire_schedule_item(item_id, db=db, admin=actor)


class StatusChange(BaseModel):
    is_active: bool
    reason: str = Field(min_length=8, max_length=500)


def change_schedule_status(schedule_id: int, payload: StatusChange, request: Request, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    schedule = check_schedule(db, actor, schedule_id)
    if schedule.operational: raise HTTPException(409, "Use the operational schedule editor")
    if payload.is_active is False and db.scalar(select(AttendanceScheduleAssignment.schedule_assign_id).where(
        AttendanceScheduleAssignment.schedule_id == schedule_id,
        AttendanceScheduleAssignment.is_active.is_(True),
        AttendanceScheduleAssignment.effective_from <= date.today(),
        (AttendanceScheduleAssignment.effective_to.is_(None) | (AttendanceScheduleAssignment.effective_to >= date.today())),
    )) is not None:
        raise HTTPException(status_code=409, detail="Active assignments reference this schedule; end them first")
    before = {"is_active": bool(schedule.is_active)}
    schedule.is_active = payload.is_active
    schedule.updated_by = actor.employee_code
    schedule.updated_at = datetime.now()
    _audit(db, actor, request, "TEAM_SCHEDULE_CHANGED", str(schedule_id), before,
           {"is_active": bool(schedule.is_active)}, payload.reason.strip())
    db.commit()
    return {"id": schedule_id, "is_active": schedule.is_active}


def create_assignment(payload: scheduling.ScheduleAssignmentInput, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    if payload.target_scope != "EMPLOYEE" or payload.target_id not in team_codes(db, actor):
        raise HTTPException(status_code=403, detail="Only team employees can receive a schedule")
    return scheduling.create_schedule_assignment(payload, db=db, admin=actor)


class AssignmentEnd(BaseModel):
    effective_to: date
    reason: str = Field(min_length=8, max_length=500)


def end_assignment(assignment_id: int, payload: AssignmentEnd, request: Request, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    assignment = check_assignment(db, actor, assignment_id)
    if db.get(AttendanceSchedule, assignment.schedule_id).operational: raise HTTPException(409, "Use the operational schedule editor")
    if not assignment.is_active or payload.effective_to < assignment.effective_from or (assignment.effective_to and payload.effective_to > assignment.effective_to):
        raise HTTPException(status_code=409, detail="Invalid assignment end date")
    before = {"effective_to": str(assignment.effective_to) if assignment.effective_to else None}
    assignment.effective_to = payload.effective_to
    assignment.updated_by = actor.employee_code
    assignment.updated_at = datetime.now()
    _audit(db, actor, request, "TEAM_ASSIGNMENT_ENDED", str(assignment_id), before,
           {"effective_to": str(assignment.effective_to)}, payload.reason.strip())
    db.commit()
    return {"id": assignment_id, "effective_to": assignment.effective_to}


def check_override(db: Session, actor: Employees, override_id: int) -> AttendanceScheduleOverride:
    override = db.get(AttendanceScheduleOverride, override_id)
    if override is None:
        raise HTTPException(status_code=404, detail="Override not found")
    check_assignment(db, actor, override.schedule_assign_id)
    if override.requested_by != actor.employee_code or override.approval_status not in {"DRAFT", "PENDING_APPROVAL"}:
        raise HTTPException(status_code=403, detail="Only your pending requests can be edited")
    return override


def create_override(payload: scheduling.ScheduleOverrideInput, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    check_assignment(db, actor, payload.schedule_assign_id)
    return scheduling.create_schedule_override(payload, db=db, admin=actor)


def update_override(override_id: int, payload: scheduling.ScheduleOverrideUpdate, request: Request, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    check_override(db, actor, override_id)
    check_assignment(db, actor, payload.schedule_assign_id)
    pending = payload.model_copy(update={"approval_status": "PENDING_APPROVAL"})
    return scheduling.update_schedule_override(override_id, pending, request, db=db, admin=actor)


def delete_override(override_id: int, request: Request, db: Session = Depends(get_db), actor: Employees = Depends(require_team_manager)):
    check_override(db, actor, override_id)
    return scheduling.delete_schedule_override(override_id, request, db=db, admin=actor)
