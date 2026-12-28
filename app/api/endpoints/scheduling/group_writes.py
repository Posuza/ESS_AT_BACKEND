"""HR-only scheduling configuration writes."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.api.dependencies.hr import hr_required
from app.api.dependencies.team import team_required
from app.core import get_db
from app.models.employees import Employees
from app.schemas.group_scheduling import EmployeeGroupCreate, EmployeeGroupUpdate, GroupShiftCreate
from app.services.scheduling.group_configuration import group_create, group_update, shift_create
from .common import write_access

router = APIRouter()

@router.post("/hr/catalog/employee-groups", status_code=201)
@hr_required(parameter="actor")
def create_group(payload: EmployeeGroupCreate, db: Session = Depends(get_db), actor: Employees = None):

    return group_create(db, payload, actor.employee_code)

@router.put("/hr/catalog/employee-groups/{code}")
@hr_required(parameter="actor")
def update_group(code: str, payload: EmployeeGroupUpdate, db: Session = Depends(get_db), actor: Employees = None):

    return group_update(db, code, payload, actor.employee_code)

@router.post("/hr/catalog/group-shifts", status_code=201)
@hr_required(parameter="actor")
def create_shift(payload: GroupShiftCreate, db: Session = Depends(get_db), actor: Employees = None):

    return shift_create(db, payload, actor.employee_code)


from app.schemas.group_scheduling import CalendarCreate, CalendarBulkCreate, CalendarUpdate, AssignmentCreate, AdjustmentCreate
from app.services.scheduling.calendar_assignment import calendar_create, calendar_bulk_create, calendar_update, assignment_create, adjustment_create
from app.api.endpoints.team_schedules import team_codes
from .common import Mode

@router.post("/hr/catalog/calendar-items", status_code=201)
@hr_required(parameter="actor")
def create_calendar(payload: CalendarCreate, db: Session = Depends(get_db), actor: Employees = None):

    return calendar_create(db,payload,actor.employee_code)

@router.post("/hr/catalog/calendar-items/bulk", status_code=201)
@hr_required(parameter="actor")
def create_calendar_bulk(payload: CalendarBulkCreate, db: Session = Depends(get_db), actor: Employees = None):

    return calendar_bulk_create(db,payload.items,actor.employee_code)


@router.put("/hr/catalog/calendar-items/{code}")
@hr_required(parameter="actor")
def update_calendar(code: str, payload: CalendarUpdate, db: Session = Depends(get_db), actor: Employees = None):

    return calendar_update(db,code,payload,actor.employee_code)


@router.post("/hr/catalog/employee-group-assignments", status_code=201)
@hr_required(parameter="actor")
def create_assignment(payload: AssignmentCreate, db: Session = Depends(get_db), actor: Employees = None):

    return assignment_create(db,payload,actor.employee_code)

@router.post("/hr/catalog/emp-shift-adjustments", status_code=201)
@hr_required(parameter="actor")
def hr_create_adjustment(payload: AdjustmentCreate, db: Session = Depends(get_db), actor: Employees = None):
    mode = "hr"

    return adjustment_create(db,payload,actor.employee_code,
                             team_codes(db,actor) if mode=="team" else None)



@router.post("/team/catalog/emp-shift-adjustments", status_code=201)
@team_required(parameter="actor")
def team_create_adjustment(payload: AdjustmentCreate, db: Session = Depends(get_db), actor: Employees = None):
    mode = "team"

    return adjustment_create(db,payload,actor.employee_code,
                             team_codes(db,actor) if mode=="team" else None)


from app.schemas.group_scheduling import AdjustmentCancel
from app.services.scheduling.calendar_assignment import adjustment_cancel

@router.post("/hr/catalog/emp-shift-adjustments/{code}/cancel")
@hr_required(parameter="actor")
def hr_cancel_adjustment(code: str, payload: AdjustmentCancel | None = None,
                      db: Session = Depends(get_db), actor: Employees = None):
    mode = "hr"

    return adjustment_cancel(db,code,payload.reason if payload else "",actor.employee_code,
                             team_codes(db,actor) if mode=="team" else None)



@router.post("/team/catalog/emp-shift-adjustments/{code}/cancel")
@team_required(parameter="actor")
def team_cancel_adjustment(code: str, payload: AdjustmentCancel | None = None,
                      db: Session = Depends(get_db), actor: Employees = None):
    mode = "team"

    return adjustment_cancel(db,code,payload.reason if payload else "",actor.employee_code,
                             team_codes(db,actor) if mode=="team" else None)


from app.services.scheduling.calendar_assignment import adjustment_update

@router.put("/hr/catalog/emp-shift-adjustments/{code}")
@hr_required(parameter="actor")
def hr_update_adjustment(code: str, payload: AdjustmentCreate,
                      db: Session = Depends(get_db), actor: Employees = None):
    mode = "hr"

    return adjustment_update(db,code,payload,actor.employee_code,
                             team_codes(db,actor) if mode=="team" else None)


@router.put("/team/catalog/emp-shift-adjustments/{code}")
@team_required(parameter="actor")
def team_update_adjustment(code: str, payload: AdjustmentCreate,
                      db: Session = Depends(get_db), actor: Employees = None):
    mode = "team"

    return adjustment_update(db,code,payload,actor.employee_code,
                             team_codes(db,actor) if mode=="team" else None)
