"""Roster drafts, publication and confirmed employee sessions."""
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.services.scheduling.code_lookup import resolve_code
from app.core import get_db
from app.api.endpoints.hr_governance import _audit
from app.models.employees import Employees
from app.models.shift import Shift
from app.services import roster_sessions as roster
from .common import Mode, roster_access, access, write_access, check_target, check_sites
from .designs import get_design
from .schemas import RosterInput, PublishRosterInput
router=APIRouter()

@router.get('/{mode}/rosters')
@authen.employee
def list_rosters(mode:Mode,db:Session=Depends(get_db),actor:Employees = None):
    roster_access(db,actor,mode);roster.require_sqlite(db)
    result=roster.rows(db,"SELECT s.schedule_code AS id,s.schedule_code AS code,s.schedule_code,s.schedule_name AS name,s.source_schedule_template_code,s.period_start AS start,CASE WHEN s.lifecycle_status='PUBLISHED' THEN COALESCE((SELECT MAX(x.work_date) FROM at_schedule_day_item x WHERE x.schedule_code=s.schedule_code AND x.is_current=1),s.period_end) ELSE s.period_end END AS end,s.lifecycle_status AS status,s.version,(SELECT count(DISTINCT m.employee_code) FROM at_schedule_member m WHERE m.schedule_code=s.schedule_code) AS member_count FROM at_schedule s WHERE s.roster_managed=1 ORDER BY s.schedule_code")
    if mode=='team':
        from app.api.endpoints.team_schedules import check_roster
        allowed=[]
        for row in result:
            try: check_roster(db,actor,row['id']); allowed.append(row)
            except HTTPException as exc:
                if exc.status_code!=403: raise
        return allowed
    return result


@router.get('/{mode}/rosters/{id}')
@authen.employee
def get_roster(mode:Mode,id:str,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id);roster.require_sqlite(db)
    result=roster.get_roster(db,id)
    result["published_until"]=roster.one(db,"SELECT MAX(work_date) AS d FROM at_schedule_day_item WHERE schedule_code=:id AND is_current=1",id=id)["d"]
    return result


@router.post('/{mode}/rosters')
@router.put('/{mode}/rosters/{id}')
@authen.employee
def save_roster(mode:Mode,p:RosterInput,request:Request,id:str|None=None,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id) if id is not None else None
    roster_access(db,actor,mode,id,write=True);roster.require_sqlite(db);check_target(db,actor,mode,p);check_sites(db,p)
    if p.source_schedule_template_code:
        d=get_design(db,actor,mode,p.source_schedule_template_code)
        p.source_schedule_template_code=d.schedule_template_code
        if not d.is_active or d.version!=p.source_design_version: raise HTTPException(409,'Design changed; regenerate calendar')
        if p.name.strip().casefold()==d.design_name.strip().casefold(): raise HTTPException(400,'Schedule name must differ from template name')
    for i in p.items:
        check_sites(db,i)
        if i.shift_code is not None:
            i.shift_code=resolve_code(db,"shift",i.shift_code)
            shift=db.get(Shift,i.shift_code)
            if shift is None or shift.mark_flag or not shift.is_active:
                raise HTTPException(409,"เลือกกะงานที่เปิดใช้งานเท่านั้น")
    for override in p.overrides: check_sites(db,override.changes)
    try:
        before=roster.get_roster(db,id) if id else {}
        payload=p.model_dump(mode='json')
        payload['overrides']=[dict(o.model_dump(mode='json'),changes=o.changes.model_dump(mode='json',exclude_unset=True)) for o in p.overrides]
        result=roster.save(db,payload,actor.employee_code,id)
        _audit(db,actor,request,'ROSTER_DRAFT_SAVED',str(result['id']),before,result,p.reason);db.commit();return result
    except IntegrityError as e:
        db.rollback();raise HTTPException(409,'Duplicate or invalid roster') from e
    except Exception:
        db.rollback();raise


@router.post('/{mode}/rosters/{id}/publish')
@authen.employee
def publish_roster(mode:Mode,id:str,p:PublishRosterInput,request:Request,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id,write=True)
    try:
        result=roster.publish(db,id,p.expected_version,actor.employee_code)
        if not result.get('replayed'):
            _audit(db,actor,request,'ROSTER_PUBLISHED',str(id),{},result,'Publish employee schedule')
        db.commit();return result
    except IntegrityError as e:
        db.rollback();raise HTTPException(409,'Conflicting published sessions') from e
    except Exception:
        db.rollback();raise


@router.get('/{mode}/rosters/{id}/sessions')
@authen.employee
def list_roster_sessions(mode:Mode,id:str,employee_code:str|None=None,work_date:date|None=None,offset:int=0,limit:int=100,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id);roster.require_sqlite(db);roster.get_roster(db,id)
    if offset<0 or not 1<=limit<=200: raise HTTPException(400,'Invalid pagination')
    where='schedule_code=:id AND is_current=1';params={'id':id}
    if employee_code: where+=' AND employee_code=:employee';params['employee']=employee_code
    if work_date: where+=' AND work_date=:day';params['day']=work_date.isoformat()
    total=roster.one(db,'SELECT count(*) AS n FROM at_schedule_day_item WHERE '+where,**params)['n']
    result=roster.rows(db,'SELECT day_item_code,day_code,employee_code,work_date,shift_sequence,day_type,shift_code,shift_name,work_mode,planned_start_at,planned_end_at,checkin_location_type,checkin_location_id,checkin_location_name,checkout_location_type,checkout_location_id,checkout_location_name,version,previous_day_item_code,status,published_at,published_by FROM at_schedule_day_item WHERE '+where+' ORDER BY work_date,employee_code,shift_sequence LIMIT :limit OFFSET :offset',**params,limit=limit,offset=offset)
    return {'total':total,'items':result}



@router.post('/{mode}/rosters/{id}/preview')
@authen.employee
def preview_roster(mode:Mode,id:str,p:PublishRosterInput,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id,write=True)
    return roster.preview(db,id,p.expected_version,actor.employee_code)
