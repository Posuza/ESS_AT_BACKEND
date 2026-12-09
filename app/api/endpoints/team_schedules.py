"""Organization scheduling access; no legacy schedule writes."""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, or_
from sqlalchemy.orm import Session
from app.api.dependencies import (
    authen,
    authorize,
    simple_authorize,
    ROUTE_ACCESS,
    require_team_scope,
)
from app.services.hr_workspace import build_hr_workspace
from app.core import get_db
from app.services.scheduling.code_lookup import resolve_code
from app.models.employees import Employees
from app.schemas.shift import ShiftTemplateCreate, ShiftTemplateResponse, ShiftTemplateUpdate
from app.models.shift_template import ShiftTemplate
from app.services.scheduling.shift_template import ShiftTemplateService
from app.api.dependencies.authorization.management_scope import visible_management_employee_codes
from app.api.dependencies.authorization.template_scope import template_owner_codes, can_manage_template, require_template_owner
router=APIRouter(prefix="/team-schedules", tags=["team_schedules"], dependencies=ROUTE_ACCESS["team_manager"])

require_team_manager = require_team_scope


def team_codes(db: Session, actor: Employees) -> set[str]:
    return {*visible_management_employee_codes(db, actor, team_only=True), actor.employee_code}


@router.get('/workspace')
@authen.employee
# @authorize.management_scope
@simple_authorize.team
def team_workspace(db:Session=Depends(get_db),actor: Employees = None):
    data=build_hr_workspace(db=db,actor=actor,include_self=True,team_mode=True); codes=team_codes(db,actor)
    employees=[e for e in data['employees'] if e['employee_code'] in codes]
    return {**data,'employees':employees,
            'fields':[f for f in data['fields'] if any(e['field_id']==f['id'] for e in employees)],
            'departments':[d for d in data['departments'] if any(e['department_id']==d['id'] for e in employees)],
            'divisions':[v for v in data['divisions'] if any(e['division_id']==v['id'] for e in employees)],
            'positions':[], 'schedules':[], 'assignments':[], 'overrides':[],
            'locations':[l for l in data['locations'] if l['is_active']], 'policies':[]}

@router.get("/shift-templates", response_model=list[ShiftTemplateResponse])
@authen.employee
# @authorize.management_scope
@simple_authorize.team
def team_shift_templates(limit: int = Query(100, ge=1, le=100), skip: int = Query(0, ge=0), management: bool = Query(False), is_active: bool | None = Query(None), db: Session = Depends(get_db), actor: Employees = None):
    stmt = select(ShiftTemplate).where(ShiftTemplate.mark_flag.is_(False))
    if management:
        owners=template_owner_codes(db,actor,mode="team")
        if owners is not None: stmt = stmt.where(or_(ShiftTemplate.is_active.is_(True), ShiftTemplate.created_by.in_(owners)))
    else:
        stmt = stmt.where(ShiftTemplate.is_active.is_(True))
    if is_active is not None:
        stmt = stmt.where(ShiftTemplate.is_active.is_(is_active))
    return list(db.scalars(stmt.order_by(ShiftTemplate.shift_template_code).offset(skip).limit(limit)).all())


def _team_template(db, actor, shift_id, *, write=False):
    code = resolve_code(db, "shift_template", shift_id)
    row = ShiftTemplateService.get_shift_by_id(db, code)
    if write: require_template_owner(db,actor,row.created_by,mode="team")
    elif not row.is_active and not can_manage_template(db,actor,row.created_by,mode="team"):
        raise HTTPException(404, "Shift template not found")
    return row


@router.get("/shift-templates/{shift_id}", response_model=ShiftTemplateResponse)
@authen.employee
# @authorize.management_scope
@simple_authorize.team
def team_template_detail(shift_id: str, db: Session = Depends(get_db), actor: Employees = None):
    return _team_template(db, actor, shift_id)


@router.post("/shift-templates", status_code=status.HTTP_201_CREATED, response_model=ShiftTemplateResponse)
@authen.employee
# @authorize.management_scope
@simple_authorize.team
def team_template_create(payload: ShiftTemplateCreate, db: Session = Depends(get_db), actor: Employees = None):
    # ESS_TEMPLATE_LOCATIONS_V1
    from app.api.endpoints.user_location_assignments import check_group
    for key in ("checkin_group_code", "checkout_group_code"):
        group = getattr(payload, key, None)
        if group:
            check_group(db, actor, group, mode="team")
    return ShiftTemplateService.create_shift(db, payload.model_copy(update={"created_by": actor.employee_code}))


@router.patch("/shift-templates/{shift_id}", response_model=ShiftTemplateResponse)
@authen.employee
# @authorize.management_scope
@simple_authorize.team
def team_template_update(shift_id: str, payload: ShiftTemplateUpdate, db: Session = Depends(get_db), actor: Employees = None):
    row = _team_template(db, actor, shift_id, write=True)
    from app.api.endpoints.user_location_assignments import check_group
    for key in ("checkin_group_code", "checkout_group_code"):
        group = getattr(payload, key, None)
        if group:
            check_group(db, actor, group, mode="team")
    return ShiftTemplateService.update_shift(db, row.shift_template_code, payload.model_copy(update={"updated_by": actor.employee_code}))


# Legacy shift routes are deliberately retired: the canonical database has
# shift templates and employee shifts, not at_shift or at_schedule.
@router.post("/shifts", status_code=410)
@router.patch("/shifts/{shift_id}", status_code=410)
@router.patch("/shifts/{shift_id}/activate", status_code=410)
@router.patch("/shifts/{shift_id}/deactivate", status_code=410)
def retired_shift_route(shift_id: str | None = None):
    raise HTTPException(410, "Legacy shifts retired; use shift templates and employee shifts")
