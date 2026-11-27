"""Legacy operational planning for Organization compatibility."""
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core import get_db
from app.api.dependencies import get_current_employee
from app.api.endpoints import team_schedules as team
from app.api.endpoints.hr_governance import _audit
from app.models.attendance_schedule import AttendanceSchedule as Schedule, AttendanceScheduleItem as Item, AttendanceScheduleAssignment as Assignment
from app.models.employees import Employees
from app.models.shift import Shift
from .common import Mode, days, today, access, write_access, check_target, belongs, check_sites
from .schemas import PlanInput
from .designs import get_design
from app.services.scheduling.roster_repository import LOC
FIELDS=('day_type','shift_id','work_mode','planned_start_time','planned_end_time','reason',*LOC)
PARENT=('target_scope','target_id',*LOC,'source_design_id','source_design_version','is_active')
router=APIRouter()

def fields(obj,names): return {k:getattr(obj,k) for k in names}


def day_data(i): return {'work_date':i.specific_date,'employee_code':i.employee_code,**fields(i,FIELDS)}


def plan_data(db,s):
    items=list(db.scalars(select(Item).where(Item.schedule_id==s.schedule_id,Item.is_current.is_(True)).order_by(Item.specific_date,Item.employee_code)))
    return {'id':s.schedule_id,'code':s.schedule_code,'name':s.schedule_name,'start':s.period_start,'end':s.period_end,'version':s.version,'created_by':s.created_by,'created_at':s.created_at,'updated_by':s.updated_by,'updated_at':s.updated_at,**fields(s,PARENT),'items':[day_data(i) for i in items]}


def get_plan(db,actor,mode,id):
    s=db.get(Schedule,id)
    if not s or not s.operational or (db.get_bind().dialect.name=='sqlite' and db.scalar(text('SELECT roster_managed FROM at_schedule WHERE schedule_id=:id'),{'id':id})): raise HTTPException(404,'Operational schedule not found')
    if mode=='team': team.check_schedule(db,actor,id)
    return s


@router.get('/{mode}/schedules')
def list_plans(mode:Mode,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    access(db,actor,mode);q=select(Schedule).where(Schedule.operational.is_(True)).order_by(Schedule.schedule_code)
    if db.get_bind().dialect.name=='sqlite': q=q.where(text('at_schedule.roster_managed = 0'))
    if mode=='team': q=q.where(Schedule.created_by==actor.employee_code,Schedule.target_scope=='EMPLOYEE',Schedule.target_id.in_(team.team_codes(db,actor)))
    return [plan_data(db,s) for s in db.scalars(q)]


@router.post('/{mode}/schedules')
@router.put('/{mode}/schedules/{schedule_id}')
def save_plan(mode:Mode,p:PlanInput,request:Request,schedule_id:int|None=None,db:Session=Depends(get_db),actor:Employees=Depends(get_current_employee)):
    write_access(db,actor,mode);s=get_plan(db,actor,mode,schedule_id) if schedule_id is not None else None
    dates=set(days(p.start,p.end));check_target(db,actor,mode,p);check_sites(db,p)
    if s and p.expected_version!=s.version: raise HTTPException(409,'Schedule changed; reopen it')
    before=plan_data(db,s) if s else {}
    if not s and p.start<today(): raise HTTPException(400,'New schedules cannot start in the past')
    if s and s.period_start<=today() and (s.period_start!=p.start or s.period_end!=p.end or any(getattr(s,k)!=getattr(p,k) for k in PARENT)): raise HTTPException(409,'Started schedules: assignment, dates, design and status are locked; future days may be edited')
    if p.source_design_id and (not s or (s.source_design_id,s.source_design_version)!=(p.source_design_id,p.source_design_version)):
        d=get_design(db,actor,mode,p.source_design_id)
        if not d.is_active or d.version!=p.source_design_version: raise HTTPException(409,'Design changed; generate again')
    incoming={(i.work_date,i.employee_code):i for i in p.items}
    if len(incoming)!=len(p.items) or {d for d,e in incoming if e is None}!=dates or any(d not in dates for d,e in incoming): raise HTTPException(400,'Exactly one shared day per date and unique individual days are required')
    current={}
    if s:
        current={(i.specific_date,i.employee_code):i for i in db.scalars(select(Item).where(Item.schedule_id==s.schedule_id,Item.is_current.is_(True)))}
    def same(old,new): return fields(old,FIELDS)==fields(new,FIELDS)
    for k in set(current)|set(incoming):
        old=current.get(k);new=incoming.get(k)
        if s and k[0]<=today() and (not old or not new or not same(old,new)): raise HTTPException(409,'Past and current-day records cannot be changed')
        if new is None or (old and same(old,new)): continue
        if new.employee_code and not belongs(db,db.get(Employees,new.employee_code),p.target_scope,p.target_id): raise HTTPException(400,'Employee is outside the assignment target')
        check_sites(db,new)
        if new.shift_id:
            sh=db.get(Shift,new.shift_id)
            if not sh or not sh.is_active or sh.mark_flag or sh.effective_from>new.work_date or (sh.effective_to and sh.effective_to<new.work_date): raise HTTPException(400,f'Invalid shift for {new.work_date}')
    # Reject overlap for the same exact scope/target, even with legacy assignments.
    if p.is_active:
        conflict=db.scalar(select(Assignment.schedule_assign_id).where(Assignment.target_scope==p.target_scope,Assignment.target_id==p.target_id,Assignment.is_active.is_(True),Assignment.lifecycle_status=='PUBLISHED',Assignment.schedule_id!=(s.schedule_id if s else -1),Assignment.effective_from<=p.end,or_(Assignment.effective_to.is_(None),Assignment.effective_to>=p.start)))
        if conflict: raise HTTPException(409,'Another assignment overlaps this target and period')
    try:
        if s is None:
            s=Schedule(schedule_code=p.code.strip(),schedule_name=p.name.strip(),operational=True,created_by=actor.employee_code,period_type='DAY',period_count=1,design_type='CUSTOM',repeat_enabled=False,repeat_type=None,repeat_interval=1,period_start=p.start,period_end=p.end);db.add(s);db.flush()
        else: s.version+=1
        s.schedule_code=p.code.strip();s.schedule_name=p.name.strip();s.period_start=p.start;s.period_end=p.end;s.updated_at=datetime.now();s.updated_by=actor.employee_code
        for k in PARENT: setattr(s,k,getattr(p,k))
        # Existing attendance/readiness/report code still needs a stable assignment ID.
        a=db.scalar(select(Assignment).where(Assignment.schedule_id==s.schedule_id))
        if a is None: a=Assignment(schedule_id=s.schedule_id,created_by=actor.employee_code);db.add(a)
        for k in ('target_scope','target_id',*LOC,'is_active'): setattr(a,k,getattr(p,k))
        a.effective_from=p.start;a.effective_to=p.end;a.updated_by=actor.employee_code;a.updated_at=datetime.now()
        for k,old in current.items():
            if k not in incoming or not same(old,incoming[k]): old.is_current=False;old.lifecycle_status='RETIRED';old.updated_at=datetime.now()
        db.flush()
        seq=max(db.scalars(select(Item.sequence_no).where(Item.schedule_id==s.schedule_id)).all(),default=0)
        for k,new in incoming.items():
            old=current.get(k)
            if old and same(old,new): continue
            seq+=1;db.add(Item(schedule_id=s.schedule_id,sequence_no=seq,match_type='DATE',specific_date=new.work_date,employee_code=new.employee_code,item_version=old.item_version+1 if old else 1,supersedes_item_id=old.schedule_item_id if old else None,**fields(new,FIELDS)))
        db.flush();after=plan_data(db,s);_audit(db,actor,request,'OPERATIONAL_SCHEDULE_SAVED',str(s.schedule_id),before,after,p.reason);db.commit();return after
    except IntegrityError as e: db.rollback();raise HTTPException(409,'Duplicate or invalid schedule') from e


