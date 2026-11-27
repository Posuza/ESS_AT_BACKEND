"""Authorized future revisions and recorded history."""
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core import get_db
from app.api.dependencies import get_current_employee
from app.api.endpoints.hr_governance import _audit
from app.models.employees import Employees
from app.services.scheduling import roster_repository as repo
from app.services.scheduling.revisions import revise_day
from .common import access, write_access
from .schemas import ReviseDayInput

router=APIRouter()

@router.post('/hr/rosters/{id}/revisions')
def revise_roster_day(id:int,p:ReviseDayInput,request:Request,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    write_access(db,actor,'hr')
    try:
        result=revise_day(db,id,p.model_dump(mode='json'),actor.employee_code)
        _audit(db,actor,request,'ROSTER_DAY_REVISED',str(id),{'session_ids':result['previous_session_ids']},result,p.reason)
        db.commit()
        return result
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409,'Conflicting session revision') from e
    except Exception:
        db.rollback()
        raise

@router.get('/hr/rosters/{id}/session-history')
def session_history(id:int,employee_code:str,work_date:date,offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=200),db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    access(db,actor,'hr');repo.require_sqlite(db);repo.get_roster(db,id)
    params=dict(id=id,e=employee_code,d=work_date.isoformat())
    where='schedule_id=:id AND employee_code=:e AND work_date=:d'
    total=repo.one(db,'SELECT count(*) AS n FROM at_schedule_session WHERE '+where,**params)['n']
    items=repo.rows(db,'SELECT session_id,shift_sequence,day_type,shift_name,planned_start_at,planned_end_at,checkin_location_name,checkout_location_name,session_version,supersedes_session_id,is_current,session_status,published_at,published_by,change_reason FROM at_schedule_session WHERE '+where+' ORDER BY shift_sequence,session_version,session_id LIMIT :limit OFFSET :offset',**params,limit=limit,offset=offset)
    return {'total':total,'items':items}

@router.get('/hr/rosters/{id}/history')
def roster_history(id:int,offset:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=100),db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    access(db,actor,'hr');repo.require_sqlite(db);repo.get_roster(db,id)
    # Audit data also includes non-JSON legacy actions. Guard every JSON operation.
    source="(SELECT log_id,employee_code,timestamp,CASE WHEN json_valid(action) THEN action ELSE '{}' END AS entry FROM audit_logs)"
    where="json_extract(entry,'$.type') IN ('ROSTER_DRAFT_SAVED','ROSTER_PUBLISHED','ROSTER_DAY_REVISED') AND CAST(json_extract(entry,'$.resource_id') AS TEXT)=:id"
    params={'id':str(id)}
    total=repo.one(db,'SELECT count(*) AS n FROM '+source+' WHERE '+where,**params)['n']
    items=repo.rows(db,"SELECT log_id,employee_code,timestamp,json_extract(entry,'$.type') AS action,json_extract(entry,'$.reason') AS reason FROM "+source+' WHERE '+where+' ORDER BY log_id DESC LIMIT :limit OFFSET :offset',**params,limit=limit,offset=offset)
    # Existing rosters may have no audit entries (e.g. imported seed data).
    # Expose actual publication metadata separately; never invent audit events.
    publication=repo.one(db,"SELECT MIN(published_at) AS first_published_at,MAX(published_at) AS last_published_at,COUNT(*) AS version_count,COALESCE(SUM(is_current),0) AS current_count FROM at_schedule_session WHERE schedule_id=:id",id=id)
    return {'total':total,'items':items,'publication':publication}
