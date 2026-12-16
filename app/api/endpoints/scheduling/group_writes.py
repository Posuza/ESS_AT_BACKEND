"""HR-only scheduling configuration writes."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.core import get_db
from app.models.employees import Employees
from app.schemas.group_scheduling import EmployeeGroupCreate, EmployeeGroupUpdate, GroupShiftCreate
from app.services.scheduling.group_configuration import group_create, group_update, shift_create
from .common import write_access

router = APIRouter()

@router.post("/hr/catalog/employee-groups", status_code=201)
@authen.employee
def create_group(payload: EmployeeGroupCreate, db: Session = Depends(get_db), actor: Employees = None):
    write_access(db, actor, "hr")
    return group_create(db, payload, actor.employee_code)

@router.put("/hr/catalog/employee-groups/{code}")
@authen.employee
def update_group(code: str, payload: EmployeeGroupUpdate, db: Session = Depends(get_db), actor: Employees = None):
    write_access(db, actor, "hr")
    return group_update(db, code, payload, actor.employee_code)

@router.post("/hr/catalog/group-shifts", status_code=201)
@authen.employee
def create_shift(payload: GroupShiftCreate, db: Session = Depends(get_db), actor: Employees = None):
    write_access(db, actor, "hr")
    return shift_create(db, payload, actor.employee_code)
