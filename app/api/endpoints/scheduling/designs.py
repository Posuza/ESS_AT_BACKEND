"""Reusable schedule designs and calendar generation."""
from datetime import date, datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core import get_db
from app.api.dependencies import get_current_employee
from app.api.endpoints.hr_governance import _audit
from app.models.attendance_schedule import ScheduleDesign, ScheduleDesignItem
from app.models.employees import Employees
from app.models.shift import Shift
from app.services.scheduling.schedule_period import schedule_period_allows
from .common import Mode, days, access, write_access
from .schemas import DesignInput, GenerateInput
router=APIRouter()

def design_data(db,d):
    rules=list(db.scalars(select(ScheduleDesignItem).where(ScheduleDesignItem.design_id==d.design_id).order_by(ScheduleDesignItem.sequence_no)))
    return {'id':d.design_id,'code':d.design_code,'name':d.design_name,'version':d.version,'is_active':d.is_active,'created_by':d.created_by,'created_at':d.created_at,'updated_by':d.updated_by,'updated_at':d.updated_at,**d.settings,'items':[{'type':r.rule['day_type'],**r.rule} for r in rules]}


def get_design(db, actor, mode, id):
    d=db.get(ScheduleDesign,id)
    if d is None or (mode=='team' and d.created_by!=actor.employee_code): raise HTTPException(404,'Design not found')
    return d


@router.get('/{mode}/designs')
def list_designs(mode:Mode,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    access(db,actor,mode)
    q=select(ScheduleDesign).order_by(ScheduleDesign.design_code)
    if mode=='team': q=q.where(ScheduleDesign.created_by==actor.employee_code)
    return [design_data(db,d) for d in db.scalars(q)]


@router.post('/{mode}/designs')
@router.put('/{mode}/designs/{design_id}')
def save_design(mode:Mode,payload:DesignInput,request:Request,design_id:int|None=None,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    write_access(db,actor,mode)
    d=get_design(db,actor,mode,design_id) if design_id is not None else None
    if d and payload.expected_version!=d.version: raise HTTPException(409,'Design changed; reopen it')
    before=design_data(db,d) if d else {}
    for i in payload.items:
        if i.shift_id is not None and not db.get(Shift,i.shift_id): raise HTTPException(400,'Shift not found')
    if not payload.schedule_code.strip() or not payload.schedule_name.strip(): raise HTTPException(400,'Code and name required')
    try:
        if d is None:
            d=ScheduleDesign(design_code=payload.schedule_code.strip(),design_name=payload.schedule_name.strip(),settings={},created_by=actor.employee_code);db.add(d);db.flush()
        else: d.version+=1
        d.design_code=payload.schedule_code.strip();d.design_name=payload.schedule_name.strip();d.is_active=payload.is_active
        d.settings=payload.model_dump(mode='json',exclude={'items','schedule_code','schedule_name','is_active','expected_version','reason'})
        d.updated_at=datetime.now();d.updated_by=actor.employee_code
        db.execute(delete(ScheduleDesignItem).where(ScheduleDesignItem.design_id==d.design_id))
        for n,i in enumerate(payload.items,1): db.add(ScheduleDesignItem(design_id=d.design_id,sequence_no=n,rule=i.model_dump(mode='json')))
        db.flush();after=design_data(db,d);_audit(db,actor,request,'SCHEDULE_TEMPLATE_SAVED',str(d.design_id),before,after,payload.reason);db.commit();return after
    except IntegrityError as e: db.rollback();raise HTTPException(409,'Duplicate or invalid design') from e


def generate_rows(settings,rules,start,end):
    from types import SimpleNamespace
    cfg=dict(settings)
    for k in ('period_start','period_end'):
        if cfg.get(k): cfg[k]=date.fromisoformat(cfg[k]) if isinstance(cfg[k],str) else cfg[k]
    s=SimpleNamespace(**cfg)
    lookup={(i['match_type'],i.get('specific_date'),i.get('cycle_week'),i.get('weekday')):i for i in rules}
    out=[]
    for d in days(start,end):
        r=None
        if schedule_period_allows(s,d,start):
            r=lookup.get(('DATE',d.isoformat(),None,None))
            if r is None and s.period_type=='MONTH': r=lookup.get(('CYCLE_DAY',None,(d.day-1)//7+1,d.isoweekday()))
            if r is None and s.period_type=='WEEK' and s.period_count>1:
                n=(d-(s.period_start or start)).days//7
                if n>=0: r=lookup.get(('CYCLE_DAY',None,n%s.period_count+1 if s.repeat_enabled else n+1,d.isoweekday()))
            if r is None: r=lookup.get(('WEEKDAY',None,None,d.isoweekday()))
        out.append({'work_date':d.isoformat(),'employee_code':None,**{k:r.get(k) if r else None for k in ('day_type','shift_id','work_mode','reason','planned_start_time','planned_end_time')}})
    return out


@router.post('/{mode}/generate')
def generate(mode:Mode,payload:GenerateInput,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    access(db,actor,mode);d=get_design(db,actor,mode,payload.design_id)
    if not d.is_active: raise HTTPException(400,'Design is inactive')
    info=design_data(db,d)
    return {'design_version':d.version,'items':generate_rows(d.settings,info['items'],payload.start,payload.end)}


