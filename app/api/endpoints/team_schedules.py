"""Organization scheduling access; no legacy schedule writes."""
import json
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, text, or_
from sqlalchemy.orm import Session
from app.api.dependencies import (
    authen,
    authorize,
    ROUTE_ACCESS,
    require_team_scope,
)
from app.services.hr_workspace import build_hr_workspace
from app.core import get_db
from app.services.scheduling.code_lookup import resolve_code
from app.models.employees import Employees
from app.models.shift import Shift
from app.schemas.shift import ShiftAction, ShiftCreate, ShiftUpdate, ShiftResponse, ShiftTemplateCreate, ShiftTemplateResponse, ShiftTemplateUpdate
from app.models.shift_template import ShiftTemplate
from app.services.scheduling.shift_template import ShiftTemplateService
from app.api.dependencies.authorization.management_scope import visible_management_employee_codes
from app.services.shift import ShiftService
router=APIRouter(prefix="/team-schedules", tags=["team_schedules"], dependencies=ROUTE_ACCESS["team_manager"])

require_team_manager = require_team_scope


def team_codes(db: Session, actor: Employees) -> set[str]:
    return {*visible_management_employee_codes(db, actor, team_only=True), actor.employee_code}


def check_roster(db,actor,id):
    row=db.execute(text("SELECT created_by,target_scope,target_id FROM at_schedule WHERE roster_managed=1 AND schedule_code=:id"),{'id':id}).mappings().first()
    if not row: raise HTTPException(404,'Roster not found')
    codes=team_codes(db,actor)
    if row['created_by']!=actor.employee_code or row['target_scope']!='EMPLOYEE' or row['target_id'] not in codes:
        raise HTTPException(403,'Roster outside your team')
    if any(e not in codes for e in db.execute(text("SELECT employee_code FROM at_schedule_member WHERE schedule_code=:id"),{'id':id}).scalars()):
        raise HTTPException(403,'Roster includes employees outside your team')
    return row


def check_shift(db,actor,shift_id):
    shift=db.get(Shift,shift_id)
    if not shift: raise HTTPException(404,'Shift not found')
    if shift.created_by!=actor.employee_code: raise HTTPException(403,'Only shifts you created can be edited')
    # Reject edits affecting other rosters' effective-dated shared rules.
    def uses_shift(value):
        if isinstance(value,dict): return value.get('shift_code')==shift_id or any(uses_shift(x) for x in value.values())
        if isinstance(value,list): return any(uses_shift(x) for x in value)
        return False
    for rule in db.execute(text("SELECT schedule_code,weekly_json FROM at_schedule_rolling_rule")).mappings():
        if uses_shift(json.loads(rule['weekly_json'])): check_roster(db,actor,rule['schedule_code'])
    for id in db.execute(text("SELECT DISTINCT schedule_code FROM at_schedule_item WHERE shift_code=:id AND is_current=1"),{'id':shift_id}).scalars():
        check_roster(db,actor,id)
    return shift

@router.get('/workspace')
@authen.employee
@authorize.management_scope
def team_workspace(db:Session=Depends(get_db),actor: Employees = None):
    data=build_hr_workspace(db=db,actor=actor,include_self=True); codes=team_codes(db,actor)
    employees=[e for e in data['employees'] if e['employee_code'] in codes]
    return {**data,'employees':employees,
            'fields':[f for f in data['fields'] if any(e['field_id']==f['id'] for e in employees)],
            'departments':[d for d in data['departments'] if any(e['department_id']==d['id'] for e in employees)],
            'divisions':[v for v in data['divisions'] if any(e['division_id']==v['id'] for e in employees)],
            'positions':[], 'schedules':[], 'assignments':[], 'overrides':[],
            'locations':[l for l in data['locations'] if l['is_active']], 'policies':[]}

@router.get("/shift-templates", response_model=list[ShiftTemplateResponse])
@authen.employee
@authorize.management_scope
def team_shift_templates(limit: int = Query(100, ge=1, le=100), skip: int = Query(0, ge=0), management: bool = Query(False), is_active: bool | None = Query(None), db: Session = Depends(get_db), actor: Employees = None):
    stmt = select(ShiftTemplate).where(ShiftTemplate.mark_flag.is_(False))
    if management:
        stmt = stmt.where(or_(ShiftTemplate.is_active.is_(True), ShiftTemplate.created_by == actor.employee_code))
    else:
        stmt = stmt.where(ShiftTemplate.is_active.is_(True))
    if is_active is not None:
        stmt = stmt.where(ShiftTemplate.is_active.is_(is_active))
    return list(db.scalars(stmt.order_by(ShiftTemplate.shift_template_code).offset(skip).limit(limit)).all())


def _team_template(db, actor, shift_id, *, write=False):
    code = resolve_code(db, "shift_template", shift_id)
    row = ShiftTemplateService.get_shift_by_id(db, code)
    own = row.created_by == actor.employee_code
    if (write and not own) or (not write and not own and not row.is_active):
        raise HTTPException(403, "Only your own shift templates can be modified; inactive templates are private")
    return row


@router.get("/shift-templates/{shift_id}", response_model=ShiftTemplateResponse)
@authen.employee
@authorize.management_scope
def team_template_detail(shift_id: str, db: Session = Depends(get_db), actor: Employees = None):
    return _team_template(db, actor, shift_id)


@router.post("/shift-templates", status_code=status.HTTP_201_CREATED, response_model=ShiftTemplateResponse)
@authen.employee
@authorize.management_scope
def team_template_create(payload: ShiftTemplateCreate, db: Session = Depends(get_db), actor: Employees = None):
    # ESS_TEMPLATE_LOCATIONS_V1
    from app.api.endpoints.user_location_assignments import check_group
    for key in ("checkin_group_code", "checkout_group_code"):
        group = getattr(payload, key, None)
        if group:
            check_group(db, actor, group)
    return ShiftTemplateService.create_shift(db, payload.model_copy(update={"created_by": actor.employee_code}))


@router.patch("/shift-templates/{shift_id}", response_model=ShiftTemplateResponse)
@authen.employee
@authorize.management_scope
def team_template_update(shift_id: str, payload: ShiftTemplateUpdate, db: Session = Depends(get_db), actor: Employees = None):
    row = _team_template(db, actor, shift_id, write=True)
    from app.api.endpoints.user_location_assignments import check_group
    for key in ("checkin_group_code", "checkout_group_code"):
        group = getattr(payload, key, None)
        if group:
            check_group(db, actor, group)
    return ShiftTemplateService.update_shift(db, row.shift_template_code, payload.model_copy(update={"updated_by": actor.employee_code}))


@router.post("/shifts", status_code=status.HTTP_201_CREATED, response_model=ShiftResponse)
@authen.employee
@authorize.management_scope
def create_shift(payload: ShiftCreate, db: Session = Depends(get_db), actor: Employees = None):
    return ShiftService.create_shift(db=db, payload=payload.model_copy(update={"created_by": actor.employee_code}))


@router.patch("/shifts/{shift_id}", response_model=ShiftResponse)
@authen.employee
@authorize.management_scope
def update_shift(shift_id: str, payload: ShiftUpdate, db: Session = Depends(get_db), actor: Employees = None):
    shift_id = resolve_code(db,"shift",shift_id)
    check_shift(db, actor, shift_id)
    return ShiftService.update_shift(db=db, shift_id=shift_id, payload=payload.model_copy(update={"updated_by": actor.employee_code}))



@router.patch("/shifts/{shift_id}/activate", response_model=ShiftResponse)
@authen.employee
@authorize.management_scope
def activate_shift(shift_id: str, payload: ShiftAction, db: Session = Depends(get_db), actor: Employees = None):
    shift_id = resolve_code(db,"shift",shift_id)
    shift = db.get(Shift, shift_id)
    if shift is None or shift.mark_flag:
        raise HTTPException(404, "Shift not found")
    if shift.created_by != actor.employee_code:
        raise HTTPException(403, "Only shifts you created can be activated")
    return ShiftService.activate_shift(db, shift_id, actor.employee_code)

@router.patch("/shifts/{shift_id}/deactivate", response_model=ShiftResponse)
@authen.employee
@authorize.management_scope
def deactivate_shift(shift_id: str, payload: ShiftAction, db: Session = Depends(get_db), actor: Employees = None):
    shift_id = resolve_code(db,"shift",shift_id)
    check_shift(db, actor, shift_id)
    return ShiftService.deactivate_shift(db, shift_id, actor.employee_code)
