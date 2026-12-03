"""Authorized future revisions and recorded history."""
from datetime import date
import json
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.services.scheduling.code_lookup import resolve_code
from app.core import get_db
from app.api.endpoints.hr_governance import _audit
from app.models.employees import Employees
from app.services.scheduling import roster_repository as repo
from app.services.scheduling.revisions import revise_day
from .common import Mode, roster_access, access, write_access
from .schemas import ReviseDayInput

router=APIRouter()

@router.post('/{mode}/rosters/{id}/revisions')
@authen.employee
def revise_roster_day(mode:Mode,id:str,p:ReviseDayInput,request:Request,db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id,write=True)
    for item in p.items:
        if item.shift_code is not None: item.shift_code=resolve_code(db,"shift",item.shift_code)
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

@router.get('/{mode}/rosters/{id}/session-history')
@authen.employee
def session_history(mode:Mode,id:str,employee_code:str,work_date:date,offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=200),db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id);repo.require_sqlite(db);repo.get_roster(db,id)
    params=dict(id=id,e=employee_code,d=work_date.isoformat())
    where='schedule_code=:id AND employee_code=:e AND work_date=:d'
    fields=('day_item_code','shift_sequence','day_type','shift_name','planned_start_at','planned_end_at','checkin_location_name','checkout_location_name','version','previous_day_item_code','is_current','status','published_at','published_by','change_reason')
    current=repo.rows(db,'SELECT * FROM at_schedule_day_item WHERE '+where,**params)
    versions={(r['day_item_code'],r['version']):{k:r.get(k) for k in fields} for r in current}
    for log in repo.rows(db,"SELECT l.day_item_code,l.old_version,l.before_data FROM at_schedule_day_item_log l JOIN at_schedule_day_item i ON i.day_item_code=l.day_item_code WHERE i.schedule_code=:id AND i.employee_code=:e AND i.work_date=:d AND l.before_data IS NOT NULL",**params):
        previous=json.loads(log['before_data'])
        if not isinstance(previous,dict) or log['old_version'] is None: continue
        key=(log['day_item_code'],log['old_version'])
        if key in versions: continue
        previous.update(day_item_code=key[0],version=key[1],is_current=0,status='SUPERSEDED')
        versions[key]={k:previous.get(k) for k in fields}
    items=sorted(versions.values(),key=lambda r:(r['shift_sequence'] or 0,r['version'],r['day_item_code']))
    return {'total':len(items),'items':items[offset:offset+limit]}

@router.get('/{mode}/rosters/{id}/history')
@authen.employee
def roster_history(mode:Mode,id:str,offset:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=100),db:Session=Depends(get_db),actor:Employees = None):
    id = resolve_code(db,"schedule",id)
    roster_access(db,actor,mode,id);repo.require_sqlite(db);repo.get_roster(db,id)
    # Audit data also includes non-JSON legacy actions. Guard every JSON operation.
    source="(SELECT log_id,employee_code,timestamp,CASE WHEN json_valid(action) THEN action ELSE '{}' END AS entry FROM at_auditlog)"
    where="json_extract(entry,'$.type') IN ('ROSTER_DRAFT_SAVED','ROSTER_PUBLISHED','ROSTER_DAY_REVISED','ROSTER_ROLLING_CONFIGURED') AND CAST(json_extract(entry,'$.resource_id') AS TEXT)=:id"
    params={'id':str(id)}
    total=repo.one(db,'SELECT count(*) AS n FROM '+source+' WHERE '+where,**params)['n']
    items=repo.rows(db,"SELECT log_id,employee_code,timestamp,json_extract(entry,'$.type') AS action,json_extract(entry,'$.reason') AS reason FROM "+source+' WHERE '+where+' ORDER BY log_id DESC LIMIT :limit OFFSET :offset',**params,limit=limit,offset=offset)
    # Existing rosters may have no audit entries (e.g. imported seed data).
    # Expose actual publication metadata separately; never invent audit events.
    publication=repo.one(db,"SELECT MIN(published_at) AS first_published_at,MAX(published_at) AS last_published_at,COUNT(*) AS version_count,COALESCE(SUM(is_current),0) AS current_count, SUM(CASE WHEN is_current=1 AND day_type='WORK' THEN 1 ELSE 0 END) AS work_count, SUM(CASE WHEN is_current=1 AND day_type='OFF' THEN 1 ELSE 0 END) AS off_count, SUM(CASE WHEN is_current=1 AND day_type='HOLIDAY' THEN 1 ELSE 0 END) AS holiday_count FROM at_schedule_day_item WHERE schedule_code=:id",id=id)
    return {'total':total,'items':items,'publication':publication}
