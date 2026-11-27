"""Roster drafts, publication and confirmed employee sessions."""
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core import get_db
from app.api.dependencies import get_current_employee
from app.api.endpoints.hr_governance import _audit
from app.models.employees import Employees
from app.services import roster_sessions as roster
from .common import access, write_access, check_target, check_sites
from .designs import get_design
from .schemas import RosterInput, PublishRosterInput
router=APIRouter()

@router.get('/hr/rosters')
def list_rosters(db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    access(db,actor,'hr');roster.require_sqlite(db)
    return roster.rows(db,"SELECT s.schedule_id AS id,s.schedule_code AS code,s.schedule_name AS name,s.period_start AS start,s.period_end AS end,s.lifecycle_status AS status,s.version,(SELECT count(*) FROM at_schedule_member m WHERE m.schedule_id=s.schedule_id) AS member_count FROM at_schedule s WHERE s.roster_managed=1 ORDER BY s.schedule_code")


@router.get('/hr/rosters/{id}')
def get_roster(id:int,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    access(db,actor,'hr');roster.require_sqlite(db);return roster.get_roster(db,id)


@router.post('/hr/rosters')
@router.put('/hr/rosters/{id}')
def save_roster(p:RosterInput,request:Request,id:int|None=None,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    write_access(db,actor,'hr');roster.require_sqlite(db);check_target(db,actor,'hr',p);check_sites(db,p)
    if p.source_design_id:
        d=get_design(db,actor,'hr',p.source_design_id)
        if not d.is_active or d.version!=p.source_design_version: raise HTTPException(409,'Design changed; regenerate calendar')
    for i in p.items: check_sites(db,i)
    try:
        before=roster.get_roster(db,id) if id else {}
        result=roster.save(db,p.model_dump(mode='json'),actor.employee_code,id)
        _audit(db,actor,request,'ROSTER_DRAFT_SAVED',str(result['id']),before,result,p.reason);db.commit();return result
    except IntegrityError as e:
        db.rollback();raise HTTPException(409,'Duplicate or invalid roster') from e
    except Exception:
        db.rollback();raise


@router.post('/hr/rosters/{id}/publish')
def publish_roster(id:int,p:PublishRosterInput,request:Request,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    write_access(db,actor,'hr')
    try:
        result=roster.publish(db,id,p.expected_version,actor.employee_code)
        if not result.get('replayed'):
            _audit(db,actor,request,'ROSTER_PUBLISHED',str(id),{},result,'Publish employee schedule')
        db.commit();return result
    except IntegrityError as e:
        db.rollback();raise HTTPException(409,'Conflicting published sessions') from e
    except Exception:
        db.rollback();raise


@router.get('/hr/rosters/{id}/sessions')
def list_roster_sessions(id:int,employee_code:str|None=None,work_date:date|None=None,offset:int=0,limit:int=100,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    access(db,actor,'hr');roster.require_sqlite(db);roster.get_roster(db,id)
    if offset<0 or not 1<=limit<=200: raise HTTPException(400,'Invalid pagination')
    where='schedule_id=:id AND is_current=1';params={'id':id}
    if employee_code: where+=' AND employee_code=:employee';params['employee']=employee_code
    if work_date: where+=' AND work_date=:day';params['day']=work_date.isoformat()
    total=roster.one(db,'SELECT count(*) AS n FROM at_schedule_session WHERE '+where,**params)['n']
    result=roster.rows(db,'SELECT session_id,employee_code,work_date,shift_sequence,day_type,shift_id,shift_code,shift_name,work_mode,planned_start_at,planned_end_at,checkin_location_type,checkin_location_id,checkin_location_name,checkout_location_type,checkout_location_id,checkout_location_name,session_version,supersedes_session_id,session_status,published_at,published_by FROM at_schedule_session WHERE '+where+' ORDER BY work_date,employee_code,shift_sequence LIMIT :limit OFFSET :offset',**params,limit=limit,offset=offset)
    return {'total':total,'items':result}



@router.post('/hr/rosters/{id}/preview')
def preview_roster(id:int,p:PublishRosterInput,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    write_access(db,actor,'hr')
    return roster.preview(db,id,p.expected_version,actor.employee_code)
