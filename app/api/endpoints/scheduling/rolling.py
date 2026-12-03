"""HR rolling roster configuration and publication."""
from datetime import date
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.services.scheduling.code_lookup import resolve_code
from app.core import get_db
from app.api.endpoints.hr_governance import _audit
from app.models.employees import Employees
from app.services.scheduling import rolling
from .common import Mode, roster_access, access, write_access, check_sites
from .schemas import RosterDayInput, DraftOverrideInput

router=APIRouter()
class Member(BaseModel):
    employee_code:str=Field(min_length=1,max_length=6)
    effective_from:date
    effective_to:date|None=None
class SharedRange(BaseModel):
    effective_from:date
    effective_to:date|None=None
    weekly:dict[str,list[RosterDayInput]]
class Config(BaseModel):
    expected_version:int=Field(ge=1)
    end:date|None=None
    weekly:dict[str,list[RosterDayInput]]
    ranges:list[SharedRange]=Field(default_factory=list,max_length=100)
    members:list[Member]=Field(min_length=1,max_length=5000)
    overrides:list[DraftOverrideInput]=Field(default_factory=list,max_length=1000)
class Window(BaseModel):
    expected_version:int=Field(ge=1)
    start:date
    end:date

@router.get('/{mode}/rosters/{id}/rolling')
@authen.employee
def get(mode:Mode,id:str,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id);return rolling.configuration(db,id)

@router.put('/{mode}/rosters/{id}/rolling')
@authen.employee
def configure(mode:Mode,id:str,p:Config,request:Request,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id,write=True)
    if mode=='team':
        from app.api.endpoints.team_schedules import team_codes
        from fastapi import HTTPException
        if any(m.employee_code not in team_codes(db,actor) for m in p.members): raise HTTPException(403,'Membership outside your team')
    for slots in p.weekly.values():
        for slot in slots:
            check_sites(db,slot)
            if slot.shift_code is not None: slot.shift_code=resolve_code(db,"shift",slot.shift_code)
    for r in p.ranges:
        for slots in r.weekly.values():
            for slot in slots:
                check_sites(db,slot)
                if slot.shift_code is not None: slot.shift_code=resolve_code(db,"shift",slot.shift_code)
    for o in p.overrides: check_sites(db,o.changes)
    data=p.model_dump(mode='json'); data['overrides']=[dict(o.model_dump(mode='json'),changes=o.changes.model_dump(mode='json',exclude_unset=True)) for o in p.overrides]
    try:
        before=rolling.configuration(db,id)
        result=rolling.configure(db,id,p.expected_version,actor.employee_code,data['weekly'],data['members'],data['overrides'],data['end'],data['ranges'])
        _audit(db,actor,request,'ROSTER_ROLLING_CONFIGURED',str(id),before,result,'Configure rolling roster');db.commit();return result
    except Exception:
        db.rollback();raise

@router.post('/{mode}/rosters/{id}/rolling/preview')
@authen.employee
def preview(mode:Mode,id:str,p:Window,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id,write=True);return rolling.run(db,id,p.expected_version,p.start.isoformat(),p.end.isoformat(),actor.employee_code)

@router.post('/{mode}/rosters/{id}/rolling/publish')
@authen.employee
def publish(mode:Mode,id:str,p:Window,request:Request,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id,write=True)
    try:
        result=rolling.run(db,id,p.expected_version,p.start.isoformat(),p.end.isoformat(),actor.employee_code,True)
        _audit(db,actor,request,'ROSTER_PUBLISHED',str(id),{},result,'Rolling publication');db.commit();return result
    except Exception:
        db.rollback();raise
