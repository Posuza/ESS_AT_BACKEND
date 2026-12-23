"""Organization scheduling access; no legacy schedule writes."""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, or_
from sqlalchemy.orm import Session
from app.api.dependencies.authorization.team import require_team_scope
from app.api.dependencies.authorization.team import team_required
from app.api.dependencies.employee import employee_required
from app.services.hr_workspace import build_hr_workspace
from app.core import get_db
from app.models.employees import Employees
from app.api.dependencies.authorization.team import visible_management_employee_codes
router=APIRouter(prefix="/team-schedules", tags=["team_schedules"], dependencies=[Depends(require_team_scope)])

require_team_manager = require_team_scope


def team_codes(db: Session, actor: Employees) -> set[str]:
    return {*visible_management_employee_codes(db, actor, team_only=True), actor.employee_code}


@router.get('/workspace')
@employee_required
@team_required
def team_workspace(db:Session=Depends(get_db),actor: Employees = None):
    data=build_hr_workspace(db=db,actor=actor,include_self=True,team_mode=True); codes=team_codes(db,actor)
    employees=[e for e in data['employees'] if e['employee_code'] in codes]
    return {**data,'employees':employees,
            'fields':[f for f in data['fields'] if any(e['field_id']==f['id'] for e in employees)],
            'departments':[d for d in data['departments'] if any(e['department_id']==d['id'] for e in employees)],
            'divisions':[v for v in data['divisions'] if any(e['division_id']==v['id'] for e in employees)],
            'positions':[], 'schedules':[], 'assignments':[], 'overrides':[],
            'locations':[l for l in data['locations'] if l['is_active']], 'policies':[]}

