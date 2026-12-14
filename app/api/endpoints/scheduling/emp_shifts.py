"""Employee shift management on the canonical attendance schema."""
import json
import hashlib
from calendar import monthrange
from datetime import date, datetime, timedelta, time
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.core.table_registry import get_table
from app.core.at_auditlog import dedicated_history
from sqlalchemy import Integer, BigInteger, select, Table, MetaData, func, literal, or_, and_, insert, update, delete, JSON, Date, DateTime, Time
from sqlalchemy.sql import quoted_name
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.core import get_db
from app.core.code_sequences import next_number, writer_lock as backend_writer_lock
from app.models.employees import Employees
from app.api.endpoints.team_schedules import team_codes
from .common import Mode, access, write_access

router = APIRouter()
def table(db,name):
    return get_table(db,name)

def rows(db,stmt):
    result=[]
    for record in db.execute(stmt).mappings():
        row=dict(record)
        for key,value in row.items():
            if isinstance(value,(date,datetime,time)):
                row[key]=value.isoformat()
            elif isinstance(value,Decimal):
                row[key]=float(value)
            elif isinstance(value,(dict,list)):
                row[key]=json.dumps(value,ensure_ascii=False,default=str)
        result.append(row)
    return result

def lock_expression(db,s):
    t=table(db,'at_time_record')
    r=table(db,'at_work_readiness')
    return or_(s.c.checkin_used_at.is_not(None),s.c.checkout_used_at.is_not(None),
        select(literal(1)).where(t.c.emp_shift_code==s.c.emp_shift_code).exists(),
        select(literal(1)).where(r.c.emp_shift_code==s.c.emp_shift_code).exists())

def typed_values(t,data):
    result={}
    for key,value in data.items():
        typ=t.c[key].type
        if isinstance(value,str):
            if isinstance(typ,DateTime): value=datetime.fromisoformat(value)
            elif isinstance(typ,Date): value=date.fromisoformat(value)
            elif isinstance(typ,Time): value=time.fromisoformat(value)
        result[key]=value
    return result

def history_order(h):
    if isinstance(h.c.emp_shift_log_code.type, Integer):
        return (h.c.emp_shift_log_code.desc(),)
    return (func.cast(func.substr(h.c.emp_shift_log_code, 4), BigInteger).desc(), h.c.emp_shift_log_code.desc())

def json_object(value):
    return json.loads(value) if isinstance(value,str) else (value or {})

def scope(db, actor, mode, employee):
    if mode == 'team' and employee not in team_codes(db, actor):
        raise HTTPException(403, 'Employee outside your team')

def shift_edit_version(row):
    """Optimistic concurrency token from the current shift, never audit history."""
    live = {key: value for key, value in row.items() if key not in ('locked', 'edit_version')}
    encoded = json.dumps(live, sort_keys=True, ensure_ascii=False, default=str, separators=(',', ':'))
    return 'live:' + hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def read(db, code):
    t=table(db,'at_emp_shift')
    found=rows(db,select(t,lock_expression(db,t).label(quoted_name('locked',True))).where(t.c.emp_shift_code==code))
    if not found: raise HTTPException(404,'Employee shift not found')
    return found[0]

@router.get('/{mode}/employee-shifts')
@authen.employee
def list_shifts(mode:Mode, db:Session=Depends(get_db), actor:Employees=None):
    access(db,actor,mode)
    t=table(db,'at_emp_shift')
    stmt=select(t,lock_expression(db,t).label(quoted_name('locked',True)))
    if mode=='team':
        stmt=stmt.where(t.c.employee_code.in_(team_codes(db,actor)))
    return rows(db,stmt.order_by(t.c.work_date.desc(),t.c.employee_code,t.c.emp_shift_code))

@router.get('/{mode}/employee-shift-calendar')
@authen.employee
def calendar_page(mode:Mode, start:date, end:date, page:int=1, size:int=10,
                  field_id:int|None=None, department_id:int|None=None,
                  division_id:int|None=None, route_id:int|None=None,
                  search:str='', status:str='all', prefer_own_department:bool=False, db:Session=Depends(get_db), actor:Employees=None):
    access(db,actor,mode)
    if not 1<=page or size not in (10,20,50) or not 0<=(end-start).days<=366 or len(search)>150:
        raise HTTPException(422,'Invalid calendar range or pagination')
    if status not in ('all','unused','in','out','nonwork','invalid','linked','CANCELLED'):
        raise HTTPException(422,'Invalid shift status')
    from sqlalchemy import MetaData, Table, select, func, case, and_, or_, literal
    from sqlalchemy.sql import quoted_name

    # Reflect the actual migrated schema; no DDL or implicit foreign keys.
    metadata = MetaData()
    def table(name):
        return get_table(db,name)
    def result(stmt):
        records = [dict(r) for r in db.execute(stmt).mappings()]
        for row in records:
            for key, value in row.items():
                if isinstance(value, (date, datetime, time)):
                    row[key] = value.isoformat()
                elif isinstance(value, Decimal) and key in ('total','shifts','empty','n'):
                    row[key] = int(value)
        return records

    e = Employees.__table__
    s = table('at_emp_shift')
    t = table('at_time_record')
    r = table('at_work_readiness')
    conditions = [or_(e.c.is_active == 1, select(literal(1)).where(s.c.employee_code == e.c.employee_code).exists())]
    if mode == 'team':
        conditions.append(e.c.employee_code.in_(sorted(team_codes(db,actor))))
    org = [
        ('field_id','field_id','fields','field_name',field_id),
        ('department_id','department_id','departments','department_name',department_id),
        ('division_id','division_id','divisions','division_name',division_id),
        ('route_id','routes_id','routes','route_name',route_id),
    ]
    options = {}
    effective_filters = {}
    for key,col,name,label,value in org:
        n=table(name)
        options[key]=result(select(n.c[key].label('id'),n.c[label].label('name')).select_from(e.join(n,n.c[key]==e.c[col])).where(*conditions).distinct().order_by(n.c[label]))
        if value is None and mode == 'team' and prefer_own_department and key in ('field_id','department_id'):
            own = getattr(actor, col, None)
            if own is not None and any(option['id'] == own for option in options[key]):
                value = own
        if value is not None:
            conditions.append(e.c[col]==value)
            effective_filters[key] = value
    full_name=func.trim(func.coalesce(e.c.first_name,'')+literal(' ')+func.coalesce(e.c.last_name,''))
    search_name=e.c.employee_code+literal(' ')+func.coalesce(e.c.first_name,'')+literal(' ')+func.coalesce(e.c.last_name,'')
    conditions.append(func.lower(search_name).like('%'+search.strip().lower()+'%'))
    eligible=select(e.c.employee_code.label('code'),full_name.label('name'),e.c.is_active).where(*conditions).cte('eligible_employees')
    locked=or_(s.c.checkin_used_at.is_not(None),s.c.checkout_used_at.is_not(None),
        select(literal(1)).where(t.c.emp_shift_code==s.c.emp_shift_code).exists(),
        select(literal(1)).where(r.c.emp_shift_code==s.c.emp_shift_code).exists())
    usage=case(
        (s.c.status=='CANCELLED','CANCELLED'),(s.c.shift_type!='WORK','nonwork'),
        (and_(s.c.checkout_used_at.is_not(None),s.c.checkin_used_at.is_(None)),'invalid'),
        (s.c.checkout_used_at.is_not(None),'out'),(s.c.checkin_used_at.is_not(None),'in'),
        (locked,'linked'),else_='unused')
    classified=select(s,locked.label(quoted_name('locked',True)),usage.label(quoted_name('usage',True))).select_from(s.join(eligible,eligible.c.code==s.c.employee_code)).cte('classified_shifts')
    matching=select(classified).where(classified.c.status=='ACTIVE' if status=='all' else classified.c.usage==status).cte('matching_shifts')
    counts=select(matching.c.employee_code,func.count().label('n')).where(matching.c.work_date.between(start,end)).group_by(matching.c.employee_code).cte('shift_counts')
    n=func.coalesce(counts.c.n,0)
    people=select(eligible,n.label('n')).select_from(eligible.outerjoin(counts,counts.c.employee_code==eligible.c.code)).where(or_(n>0,and_(literal(status=='all'),eligible.c.is_active==1))).cte('calendar_people')
    totals=result(select(func.count().label('total'),func.coalesce(func.sum(people.c.n),0).label('shifts'),func.coalesce(func.sum(case((people.c.n==0,1),else_=0)),0).label(quoted_name('empty',True))))[0]
    page=min(page,max(1,(totals['total']+size-1)//size))
    ordering=case((people.c.code==actor.employee_code,0),else_=1) if mode=='team' else (people.c.n>0).desc()
    page_people=result(select(people).order_by(ordering,people.c.code).limit(size).offset((page-1)*size))
    dates=result(select(func.max(case((matching.c.work_date<start,matching.c.work_date))).label('previous_date'),func.min(case((matching.c.work_date>end,matching.c.work_date))).label('next_date')))[0]
    rows=result(select(classified).where(classified.c.work_date.between(start,end),classified.c.employee_code.in_([p['code'] for p in page_people])).order_by(classified.c.work_date,classified.c.employee_code,classified.c.emp_shift_code)) if page_people else []
    return dict(**totals,**dates,page=page,employees=page_people,rows=rows,options=options,effective_filters=effective_filters)


@router.get('/team/daily-schedule')
@authen.employee
def team_daily_schedule(start:date, end:date, employee_code:str|None=None,
                        db:Session=Depends(get_db), actor:Employees=None):
    """Read one team employee's daily shifts; never infer leave or swaps from gaps."""
    access(db,actor,'team')
    if not 0 <= (end-start).days <= 30:
        raise HTTPException(422,'Choose a range of 1–31 days')
    codes=team_codes(db,actor)
    target=employee_code or actor.employee_code
    if target not in codes:
        raise HTTPException(403,'Employee outside your team')
    e=Employees.__table__
    employees=rows(db,select(e.c.employee_code,e.c.first_name,e.c.last_name)
        .where(e.c.employee_code.in_(sorted(codes)),e.c.is_active==1)
        .order_by(e.c.employee_code))
    if not any(person['employee_code']==target for person in employees):
        raise HTTPException(404,'Active employee not found')
    s=table(db,'at_emp_shift')
    records=rows(db,select(s.c.emp_shift_code,s.c.work_date,s.c.shift_type,s.c.shift_name,
        s.c.planned_start_at,s.c.planned_end_at,s.c.remark,s.c.updated_at,
        lock_expression(db,s).label(quoted_name('locked',True)))
        .where(s.c.employee_code==target,s.c.work_date.between(start,end),s.c.status=='ACTIVE')
        .order_by(s.c.work_date,s.c.planned_start_at,s.c.emp_shift_code))
    # Optional structured schedule exceptions; older databases remain readable.
    from sqlalchemy import inspect
    if records and inspect(db.connection()).has_table('at_emp_shift_adjustment'):
        adj=table(db,'at_emp_shift_adjustment')
        details=rows(db,select(adj).where(adj.c.emp_shift_code.in_([r['emp_shift_code'] for r in records])))
        by_code={item['emp_shift_code']:item for item in details}
        for record in records:
            item=by_code.get(record['emp_shift_code'])
            if item:
                # Ignore stale adjustment metadata after a canonical shift edit.
                if str(item['shift_updated_at']) == str(record.get('updated_at')):
                    record['adjustment']=item
    return dict(employee_code=target,employees=employees,rows=records)


@router.get('/{mode}/employee-shifts/{code}')
@authen.employee
def get_shift(mode:Mode, code:str, db:Session=Depends(get_db), actor:Employees=None):
    access(db,actor,mode); row=read(db,code); scope(db,actor,mode,row['employee_code']); return dict(row,edit_version=shift_edit_version(row))

@router.get('/{mode}/employee-shifts/{code}/history')
@authen.employee
def history(mode:Mode, code:str, db:Session=Depends(get_db), actor:Employees=None):
    access(db,actor,mode)
    t=table(db,'at_emp_shift')
    h=table(db,'at_emp_shift_log')
    owner=db.scalar(select(t.c.employee_code).where(t.c.emp_shift_code==code))
    if not owner:
        deleted=db.scalar(select(h.c.before_data).where(h.c.emp_shift_code==code,h.c.action=='DELETED').order_by(*history_order(h)).limit(1))
        owner=json_object(deleted).get('employee_code')
    if not owner: raise HTTPException(404,'Employee shift not found')
    scope(db,actor,mode,owner)
    return rows(db,select(h).where(h.c.emp_shift_code==code).order_by(h.c.changed_at.desc(),*history_order(h)))

@router.get('/{mode}/employee-shift-deletions')
@authen.employee
def deleted_shifts(mode:Mode, employee_code:str, work_date:date, db:Session=Depends(get_db), actor:Employees=None):
    access(db,actor,mode);scope(db,actor,mode,employee_code)
    h=table(db,'at_emp_shift_log')
    records=rows(db,select(h).where(h.c.action=='DELETED').order_by(*history_order(h)))
    return [r for r in records if json_object(r['before_data']).get('employee_code')==employee_code and str(json_object(r['before_data']).get('work_date'))==work_date.isoformat()]

class CustomShift(BaseModel):
    shift_name:str|None=Field(default=None,max_length=150)
    remark:str|None=Field(default=None,max_length=1000)
    shift_type:Literal['WORK','OFF','HOLIDAY','OTHER']='WORK'
    planned_start_at:datetime|None=None
    planned_end_at:datetime|None=None
    break_minutes:int=Field(default=0,ge=0,le=1440)
    break_start_at:datetime|None=None
    break_end_at:datetime|None=None
    overtime_mode:Literal['NONE','FIXED','ADDITIONAL']='NONE'
    overtime_start_at:datetime|None=None
    overtime_end_at:datetime|None=None
    checkin_open_at:datetime|None=None
    checkin_close_at:datetime|None=None
    checkout_open_at:datetime|None=None
    checkout_close_at:datetime|None=None
    grace_in_minutes:int=Field(default=0,ge=0,le=1440)
    grace_out_minutes:int=Field(default=0,ge=0,le=1440)

class BulkAdjustment(BaseModel):
    shift_name:str|None=Field(default=None,min_length=1,max_length=150)
    remark:str|None=Field(default=None,max_length=1000)
    break_minutes:int|None=Field(default=None,ge=0,le=1440)
    break_start_time:time|None=None
    break_end_time:time|None=None
    overtime_mode:Literal['NONE','FIXED','ADDITIONAL']|None=None
    overtime_start_time:time|None=None
    overtime_end_time:time|None=None
    checkin_open_offset:int|None=None
    checkin_close_offset:int|None=None
    checkout_open_offset:int|None=None
    checkout_close_offset:int|None=None
    grace_in_minutes:int|None=Field(default=None,ge=0,le=1440)
    grace_out_minutes:int|None=Field(default=None,ge=0,le=1440)

class ShiftInput(BaseModel):
    adjustment:BulkAdjustment|None=None
    planned_start_time:time|None=None
    planned_end_time:time|None=None
    employee_code:str=Field(min_length=1,max_length=6)
    work_date:date
    shift_template_code:str|None=Field(default=None,pattern=r'^(?:st|sht)[0-9]+$')
    custom:CustomShift|None=None
    work_mode:Literal['ONSITE','WFH']='ONSITE'
    checkin_location_id:int|None=Field(default=None,gt=0)
    checkin_location_type:Literal['SPECIFIED','UNSPECIFIED','GROUP_ASSIGNMENT','MULTI_GROUP_ASSIGNMENT']|None=None
    checkin_group_code:str|None=Field(default=None,min_length=1,max_length=64)
    checkout_location_id:int|None=Field(default=None,gt=0)
    checkout_location_type:Literal['SPECIFIED','UNSPECIFIED','GROUP_ASSIGNMENT','MULTI_GROUP_ASSIGNMENT']|None=None
    checkout_group_code:str|None=Field(default=None,min_length=1,max_length=64)
    reason:str=Field(min_length=8,max_length=500)
    expected_version:str|None=None
    expected_log_code:str|None=None  # legacy wire alias for live token only

class CancelInput(BaseModel):
    reason:str=Field(min_length=1,max_length=500)
    expected_version:str|None=None
    expected_log_code:str|None=None  # legacy wire alias for live token only

class ScheduleSlotInput(BaseModel):
    adjustment:BulkAdjustment|None=None
    planned_start_time:time|None=None
    planned_end_time:time|None=None
    shift_template_code:str|None=Field(default=None,pattern=r'^(?:st|sht)[0-9]+$')
    custom:CustomShift|None=None
    work_mode:Literal['ONSITE','WFH']='ONSITE'
    checkin_location_id:int|None=Field(default=None,gt=0)
    checkin_location_type:Literal['SPECIFIED','UNSPECIFIED','GROUP_ASSIGNMENT','MULTI_GROUP_ASSIGNMENT']|None=None
    checkin_group_code:str|None=Field(default=None,min_length=1,max_length=64)
    checkout_location_id:int|None=Field(default=None,gt=0)
    checkout_location_type:Literal['SPECIFIED','UNSPECIFIED','GROUP_ASSIGNMENT','MULTI_GROUP_ASSIGNMENT']|None=None
    checkout_group_code:str|None=Field(default=None,min_length=1,max_length=64)

class ScheduleDayInput(BaseModel):
    work_date:date
    slots:list[ScheduleSlotInput]=Field(default_factory=list,max_length=12)

class ScheduleOverrideInput(ScheduleDayInput):
    employee_code:str=Field(min_length=1,max_length=6)

class EmployeeScheduleInput(BaseModel):
    employee_codes:list[str]=Field(min_length=1)
    start_date:date
    end_date:date
    effective_date:date | None = None
    days:list[ScheduleDayInput]=Field(min_length=1,max_length=123)
    overrides:list[ScheduleOverrideInput]=Field(default_factory=list)
    reason:str=Field(min_length=8,max_length=500)

class ScheduleExistingQuery(BaseModel):
    employee_codes:list[str]=Field(min_length=1)
    start_date:date
    end_date:date

def writer_lock(db):
    backend_writer_lock(db)

def require_current_or_future(day):
    if isinstance(day, str):
        day = date.fromisoformat(day)
    if day < datetime.now(ZoneInfo('Asia/Bangkok')).date():
        raise HTTPException(409, 'Past employee shifts are read-only')


def guard_day_conflict(db, data, exclude_code=None):
    t=table(db,'at_emp_shift')
    stmt=select(t.c.shift_type).where(t.c.employee_code==data['employee_code'],t.c.work_date==date.fromisoformat(str(data['work_date'])),t.c.status=='ACTIVE')
    if exclude_code is not None: stmt=stmt.where(t.c.emp_shift_code!=exclude_code)
    others=rows(db,stmt)
    nonwork = {'OFF', 'HOLIDAY'}
    if any(r['shift_type'] in nonwork for r in others) or (data['shift_type'] in nonwork and others):
        raise HTTPException(409, 'Day off or holiday cannot coexist with other active shifts')


def guard_work_overlap(db, data, exclude_code=None):
    """Reject intersecting work/fixed OT intervals, including adjacent work dates."""
    if data['shift_type'] not in {'WORK','OFF','HOLIDAY'}:
        return
    def intervals(row):
        if row['shift_type'] != 'WORK' and not row['planned_start_at'] and not row['planned_end_at']:
            return []
        result = []
        for a, b in [('planned_start_at', 'planned_end_at'), ('overtime_start_at', 'overtime_end_at')]:
            if a.startswith('overtime') and row['overtime_mode'] != 'FIXED':
                continue
            x, y = row[a], row[b]
            if x is None or y is None:
                if a.startswith('planned') or row['overtime_mode'] == 'FIXED':
                    raise HTTPException(409, 'Working shift has missing time data; review shift before saving')
                continue
            try:
                start, end = datetime.fromisoformat(str(x)), datetime.fromisoformat(str(y))
                if start.tzinfo is not None or end.tzinfo is not None or end <= start:
                    raise ValueError('Invalid interval')
            except ValueError:
                raise HTTPException(409, 'Working shift has invalid time data; review shift before saving')
            result.append((start, end))
        return result
    incoming = intervals(data)
    if not incoming: return
    t=table(db,'at_emp_shift')
    # Compare actual timestamps in Python to avoid dialect-specific date functions.
    stmt=select(t).where(t.c.employee_code==data['employee_code'],t.c.status=='ACTIVE',t.c.shift_type.in_(['WORK','OFF','HOLIDAY']))
    if exclude_code is not None: stmt=stmt.where(t.c.emp_shift_code!=exclude_code)
    others=rows(db,stmt)
    for other in others:
        if any(a < d and c < b for a,b in incoming for c,d in intervals(other)):
            raise HTTPException(409, f"Shift time overlaps existing shift {other['emp_shift_code']}")


def edit_guard(db, row, expected):
    require_current_or_future(row['work_date'])
    if row['locked'] or row['status']!='ACTIVE': raise HTTPException(409,'Employee shift is used or cancelled')
    if not expected or shift_edit_version(row)!=expected: raise HTTPException(409,'Shift changed; reload current shift')

def custom_values(p):
    c=p.custom
    values=c.model_dump()
    values['remark']=(c.remark or '').strip() or None
    def fail(message): raise HTTPException(422,message)
    times=[k for k in values if k.endswith('_at')]
    for key in times:
        v=values[key]
        if c.shift_type=='WORK' and v is not None and (v.tzinfo is not None or v.date()<p.work_date-timedelta(days=1) or v.date()>p.work_date+timedelta(days=2)):
            fail('Use local shift dates and times')
    def pair(a,b,required=False,allow_equal=False):
        x,y=values[a],values[b]
        if x is None and y is None and not required:return None,None
        if x is None or y is None or y<x or (y==x and not allow_equal):fail('Invalid time range: '+a)
        return x,y
    if c.shift_type=='WORK':
        if not (c.shift_name or '').strip():fail('Shift name required')
        start,end=pair('planned_start_at','planned_end_at',True)
        if start.date()!=p.work_date or end-start>timedelta(days=1):fail('Shift must start on work date and last no more than 24 hours')
        duration=int((end-start).total_seconds()//60)
        bs,be=pair('break_start_at','break_end_at')
        if bs is not None and (bs<start or be>end or int((be-bs).total_seconds()//60)!=c.break_minutes):fail('Break range must match break minutes and be within shift')
        if c.break_minutes>=duration:fail('Break must be shorter than shift')
        if c.overtime_mode=='FIXED':
            os,oe=pair('overtime_start_at','overtime_end_at',True)
            if os<end or oe-os>timedelta(days=1):fail('Fixed overtime must start after shift and last no more than 24 hours')
        else:values['overtime_start_at']=values['overtime_end_at']=None
        pair('checkin_open_at','checkin_close_at',True,True)
        pair('checkout_open_at','checkout_close_at',True,True)
        values['work_minutes']=duration-c.break_minutes
        values['work_mode']=p.work_mode
    else:
        # OFF/HOLIDAY reuse break fields. Untimed legacy records remain valid.
        if c.shift_type in {'OFF','HOLIDAY'}:
            bs,be=values['break_start_at'],values['break_end_at']
            if bs is None and be is None and c.break_minutes == 0:
                bs=be=None
            else:
                if bs is None or be is None or bs.tzinfo is not None or be.tzinfo is not None:
                    fail('Rest requires local start and end timestamps')
                if bs.date()!=p.work_date or not timedelta(0)<be-bs<=timedelta(days=1):
                    fail('Rest must start on work date and last at most 24 hours')
                if (be-bs).total_seconds()!=c.break_minutes*60 or c.break_minutes<=0:
                    fail('Rest duration must match timestamps')
            for k in times:values[k]=None
            values.update(planned_start_at=bs,planned_end_at=be,break_start_at=bs,break_end_at=be,
                          work_minutes=0,grace_in_minutes=0,grace_out_minutes=0,overtime_mode='NONE',work_mode=None)
        else:
            for k in times:values[k]=None
            values.update(work_minutes=0,break_minutes=0,grace_in_minutes=0,grace_out_minutes=0,overtime_mode='NONE',work_mode=None)
    for k in times:
        if values[k] is not None:values[k]=values[k].isoformat(sep=' ')
    return dict(values,employee_code=p.employee_code,work_date=p.work_date.isoformat())

@router.get('/{mode}/employee-shift-template-preview')
@authen.employee
def preview_template(mode:Mode, employee_code:str, work_date:date, shift_template_code:str, db:Session=Depends(get_db), actor:Employees=None):
    write_access(db,actor,mode);scope(db,actor,mode,employee_code)
    p=ShiftInput(employee_code=employee_code,work_date=work_date,shift_template_code=shift_template_code,reason='Template preview')
    data,_=build(db,p)
    return data

def build(db,p):
    employee=db.get(Employees,p.employee_code)
    if not employee or not employee.is_active: raise HTTPException(422,'Employee is not active')
    if p.custom is not None:
        data=custom_values(p)
    else:
        if not p.shift_template_code: raise HTTPException(422,'Select template or enter shift details')
        template=table(db,'at_shift_template')
        found=rows(db,select(template).where(template.c.shift_template_code==p.shift_template_code,template.c.is_active==1,template.c.mark_flag==0,template.c.effective_from<=p.work_date,or_(template.c.effective_to.is_(None),template.c.effective_to>=p.work_date)))
        if not found: raise HTTPException(422,'Shift template unavailable for date')
        t=found[0]; day=p.work_date
        start=datetime.combine(day,time.fromisoformat(t['start_time'])); end=datetime.combine(day,time.fromisoformat(t['end_time']))+timedelta(days=int(t['crosses_midnight']))
        if p.planned_start_time is not None or p.planned_end_time is not None:
            start=datetime.combine(day,p.planned_start_time or time.fromisoformat(t['start_time']))
            end=datetime.combine(day,p.planned_end_time or time.fromisoformat(t['end_time']))
            if end<=start: end+=timedelta(days=1)
        if end<=start: raise HTTPException(422,'Invalid template time range')
        def pair(a,b):
            if not a or not b:return None,None
            x=datetime.combine(day,time.fromisoformat(a)); y=datetime.combine(day,time.fromisoformat(b))
            if x<start:x+=timedelta(days=1)
            if y<=x:y+=timedelta(days=1)
            return x,y
        bs,be=pair(t['break_start_time'],t['break_end_time']); os,oe=pair(t['overtime_start_time'],t['overtime_end_time']) if t['overtime_mode']=='FIXED' else (None,None)
        fmt=lambda x:x.isoformat(sep=' ') if x else None
        data=dict(employee_code=p.employee_code,work_date=day.isoformat(),shift_name=t['shift_template_name'],shift_type='WORK',work_mode=p.work_mode,planned_start_at=fmt(start),planned_end_at=fmt(end),break_start_at=fmt(bs),break_end_at=fmt(be),overtime_start_at=fmt(os),overtime_end_at=fmt(oe))
        for k in ('work_minutes','break_minutes','overtime_mode','grace_in_minutes','grace_out_minutes'):data[k]=t[k]
        data['work_minutes']=int((end-start).total_seconds()//60)-data['break_minutes']
        for kind,anchor in [('checkin',start),('checkout',oe or end)]:
            data[kind+'_open_at']=fmt(anchor-timedelta(minutes=t[kind+'_open_before_minutes']))
            data[kind+'_close_at']=fmt(anchor+timedelta(minutes=t[kind+'_open_after_minutes']))
        if t.get('shift_type','WORK') in {'OFF','HOLIDAY'}:
            duration=int((end-start).total_seconds()//60)
            adjustment=p.adjustment.model_dump(exclude_unset=True) if p.adjustment else {}
            rest=CustomShift(shift_type=t['shift_type'],shift_name=adjustment.get('shift_name') or t['shift_template_name'],
                remark=adjustment.get('remark'),break_minutes=duration,break_start_at=start,break_end_at=end)
            data=custom_values(p.model_copy(update={'custom':rest}))
    if p.adjustment is not None and data['shift_type']=='WORK':
        a=p.adjustment.model_dump(exclude_unset=True)
        if 'remark' in a:data['remark']=(a['remark'] or '').strip() or None
        start=datetime.fromisoformat(data['planned_start_at']); end=datetime.fromisoformat(data['planned_end_at'])
        for k in ('shift_name','break_minutes','overtime_mode','grace_in_minutes','grace_out_minutes'):
            if k in a and a[k] is not None:data[k]=a[k]
        for prefix,anchor in [('break',start),('overtime',end)]:
            for suffix in ('start','end'):
                key=prefix+'_'+suffix+'_time'
                if key in a:
                    v=a[key]; stamp=datetime.combine(anchor.date(),v) if v is not None else None
                    if stamp is not None and stamp<anchor:stamp+=timedelta(days=1)
                    data[prefix+'_'+suffix+'_at']=stamp
        if data['break_minutes']==0:data['break_start_at']=data['break_end_at']=None
        for kind,anchor in [('checkin',start),('checkout',datetime.fromisoformat(str(data['overtime_end_at'])) if data['overtime_mode']=='FIXED' and data['overtime_end_at'] else end)]:
            for edge in ('open','close'):
                key=kind+'_'+edge+'_offset'
                if a.get(key) is not None:data[kind+'_'+edge+'_at']=anchor+timedelta(minutes=a[key])
    if p.custom is None and (p.adjustment is not None or p.planned_start_time is not None or p.planned_end_time is not None):
        custom=CustomShift(**data)
        data=custom_values(p.model_copy(update={'custom':custom}))
    data.setdefault('remark', None)
    locations={}
    for kind in ('checkin','checkout'):
        site_id=getattr(p,kind+'_location_id') if data['shift_type']=='WORK' else None; site=None
        kind_type=getattr(p,kind+'_location_type',None)
        # ESS_TEMPLATE_LOCATIONS_V1
        if data['shift_type']=='WORK' and p.custom is None and kind_type is None and site_id is None and getattr(p,kind+'_group_code',None) is None and t.get(kind+'_location_type'):
            kind_type=t[kind+'_location_type']
            site_id=t.get(kind+'_location_id')
            p=p.model_copy(update={kind+'_group_code':t.get(kind+'_group_code')})
        group_code=getattr(p,kind+'_group_code',None)
        data[kind+'_group_code']=None
        if group_code is not None and (data['shift_type']!='WORK' or kind_type!='GROUP_ASSIGNMENT'):
            raise HTTPException(422,'Group code requires a working GROUP_ASSIGNMENT shift')
        if data['shift_type']=='WORK' and kind_type=='MULTI_GROUP_ASSIGNMENT':
            if site_id is not None or group_code is not None:
                raise HTTPException(422,'Automatic group policy cannot specify a site or group')
            from app.services.attendance_group_gate import policy_group_sites
            if not policy_group_sites(db,p.employee_code,p.work_date,kind_type):
                raise HTTPException(422,'No eligible group location for this employee and date')
            name='สถานที่ตามกลุ่มผู้ใช้'
            data.update({kind+'_location_type':kind_type,kind+'_location_id':None,kind+'_location_name':name})
            locations[kind]={'type':kind_type,'id':None,'name':name,'group_code':None}
            continue
        if data['shift_type']=='WORK' and kind_type=='GROUP_ASSIGNMENT':
            if site_id is not None: raise HTTPException(422,'Group assignment must not specify a site ID')
            from app.services.attendance_group_gate import policy_group_sites
            if not policy_group_sites(db,p.employee_code,p.work_date,kind_type):
                raise HTTPException(422,'No eligible group location for this employee and date')
            name='สถานที่ตามกลุ่มผู้ใช้'
            data.update({kind+'_location_type':kind_type,kind+'_location_id':None,kind+'_location_name':name})
            locations[kind]={'type':kind_type,'id':None,'name':name,'group_code':None}
            continue
        if data['shift_type']=='WORK' and kind_type is not None and ((kind_type=='SPECIFIED') != (site_id is not None)):
            raise HTTPException(422,'Invalid location type and ID')
        if site_id is not None:
            site_table=table(db,'at_site_location')
            result=rows(db,select(site_table).where(site_table.c.location_id==site_id,site_table.c.is_active==1))
            if not result:raise HTTPException(422,'Location is not active')
            site=result[0]
        data.update({kind+'_location_type':('SPECIFIED' if site else 'UNSPECIFIED') if data['shift_type']=='WORK' else None,kind+'_location_id':site_id,kind+'_location_name':site['location_name'] if site else None})
        locations[kind]={'type':'SPECIFIED','id':site_id,'name':site['location_name'],'latitude':site['latitude'],'longitude':site['longitude'],'radius_meter':site['radius_meter'],'grace_meter':site['grace_meter']} if site else {'type':'UNSPECIFIED'}
    return data,locations

def log(db,actor,code,action,before,after,reason,locations=None,template=None):
    snapshot={'emp_shift':after,'location_rules_snapshot':locations or {},'shift_template_code':template}
    h=table(db,'at_emp_shift_log')
    def payload(value,column):
        if value is None: return None
        serialized=json.dumps(value,ensure_ascii=False,default=str)
        return json.loads(serialized) if isinstance(h.c[column].type,JSON) else serialized
    key={} if isinstance(h.c.emp_shift_log_code.type,Integer) else {'emp_shift_log_code':f"esl{next_number(db,'esl')}"}
    db.execute(insert(h).values(**key,emp_shift_code=code,action=action,before_data=payload(before,'before_data'),after_data=payload(snapshot if after is not None else None,'after_data'),change_reason=reason,changed_by=actor.employee_code))

def schedule_intervals(data):
    if data['shift_type'] not in {'WORK','OFF','HOLIDAY'} or not data['planned_start_at']: return []
    pairs=[('planned_start_at','planned_end_at')]
    if data['overtime_mode']=='FIXED': pairs.append(('overtime_start_at','overtime_end_at'))
    return [(datetime.fromisoformat(data[a]),datetime.fromisoformat(data[b])) for a,b in pairs]

def max_schedule_end(start: date) -> date:
    year, month = divmod(start.year * 12 + start.month - 1 + 4, 12)
    month += 1
    boundary = date(year, month, min(start.day, monthrange(year, month)[1]))
    return boundary - timedelta(days=1)


def validate_schedule_range(start: date, end: date):
    if end < start or end > max_schedule_end(start):
        raise HTTPException(422, 'Choose a date range of 1 day to 4 calendar months')


def schedule_targets(db,actor,mode,p:EmployeeScheduleInput):
    validate_schedule_range(p.start_date, p.end_date)
    effective = p.effective_date or p.start_date
    if not p.start_date <= effective <= p.end_date:
        raise HTTPException(422, "Effective date must be within the selected range")
    require_current_or_future(effective)
    codes=list(dict.fromkeys(p.employee_codes))
    if len(codes)!=len(p.employee_codes): raise HTTPException(422,'Select each employee once')
    if mode=='team':
        allowed=team_codes(db,actor)
        if any(code not in allowed for code in codes):
            raise HTTPException(403,'Employee outside your team')
    days=[effective+timedelta(days=i) for i in range((p.end_date-effective).days+1)]
    shared={entry.work_date:entry.slots for entry in p.days}
    if len(shared)!=len(p.days) or set(shared)!=set(days):
        raise HTTPException(422,'Provide one plan for each date in the range')
    overrides={(entry.employee_code,entry.work_date):entry.slots for entry in p.overrides}
    if len(overrides)!=len(p.overrides) or any(code not in codes or day not in shared for code,day in overrides):
        raise HTTPException(422,'Invalid or duplicate employee override')
    count=sum(len(overrides.get((code,day),shared[day])) for day in days for code in codes)
    if count<1:
        raise HTTPException(422,'Choose at least one shift')
    return codes,days,shared,overrides,count

@router.post('/{mode}/employee-shifts/schedule/existing')
@authen.employee
def existing_employee_schedule(mode:Mode,p:ScheduleExistingQuery,db:Session=Depends(get_db),actor:Employees=None):
    access(db,actor,mode)
    validate_schedule_range(p.start_date, p.end_date)
    codes=list(dict.fromkeys(p.employee_codes))
    if mode=='team':
        allowed=team_codes(db,actor)
        if any(code not in allowed for code in codes):
            raise HTTPException(403,'Employee outside your team')
    t=table(db,'at_emp_shift')
    keys='emp_shift_code employee_code work_date shift_name shift_type remark planned_start_at planned_end_at status break_minutes break_start_at break_end_at overtime_mode overtime_start_at overtime_end_at checkin_open_at checkin_close_at checkout_open_at checkout_close_at checkin_location_name checkout_location_name grace_in_minutes grace_out_minutes'.split()
    found=rows(db,select(*(t.c[k] for k in keys),lock_expression(db,t).label(quoted_name('locked',True))).where(t.c.employee_code.in_(codes),t.c.work_date.between(p.start_date,p.end_date)).order_by(t.c.work_date,t.c.employee_code,t.c.planned_start_at,t.c.emp_shift_code))
    return {'rows':found,'count':len(found)}

def schedule_plan(db,p,codes,days,shared,overrides):
    planned=[];conflicts=[];prior_intervals={code:[] for code in codes};prior_kinds={}
    for day in days:
        for code in codes:
            for slot in overrides.get((code,day),shared[day]):
                try:
                    if not slot.shift_template_code and not slot.custom:
                        raise HTTPException(422,'Select a shift template or custom shift')
                    item=ShiftInput(employee_code=code,work_date=day,shift_template_code=slot.shift_template_code,
                                    custom=slot.custom,work_mode=slot.work_mode,adjustment=slot.adjustment,
                                    planned_start_time=slot.planned_start_time,planned_end_time=slot.planned_end_time,
                                    checkin_location_id=slot.checkin_location_id,
                                    checkout_location_id=slot.checkout_location_id,checkin_location_type=slot.checkin_location_type,checkout_location_type=slot.checkout_location_type,checkin_group_code=slot.checkin_group_code,checkout_group_code=slot.checkout_group_code,reason=p.reason)
                    data,_=build(db,item)
                    guard_day_conflict(db,data)
                    guard_work_overlap(db,data)
                    kinds=prior_kinds.setdefault((code,day),[])
                    if kinds and (data['shift_type'] in {'OFF','HOLIDAY'} or any(kind in {'OFF','HOLIDAY'} for kind in kinds)):
                        raise HTTPException(409,'Day off cannot coexist with another shift')
                    intervals=schedule_intervals(data)
                    if any(a<d and c<b for a,b in intervals for c,d in prior_intervals[code]):
                        raise HTTPException(409,'Shift time overlaps another shift in this schedule')
                    kinds.append(data['shift_type'])
                    prior_intervals[code].extend(intervals)
                    planned.append(item)
                except HTTPException as exc:
                    conflicts.append({'employee_code':code,'work_date':day.isoformat(),'message':exc.detail})
    return planned,conflicts

@router.post('/{mode}/employee-shifts/schedule/preview')
@authen.employee
def preview_employee_schedule(mode:Mode,p:EmployeeScheduleInput,db:Session=Depends(get_db),actor:Employees=None):
    write_access(db,actor,mode)
    codes,days,shared,overrides,count=schedule_targets(db,actor,mode,p)
    _,conflicts=schedule_plan(db,p,codes,days,shared,overrides)
    return {'employee_count':len(codes),'day_count':len(days),'shift_count':count,
            'can_submit':not conflicts,'conflicts':conflicts}

@router.post('/{mode}/employee-shifts/schedule')
@dedicated_history
@authen.employee
def create_employee_schedule(mode:Mode,p:EmployeeScheduleInput,db:Session=Depends(get_db),actor:Employees=None):
    write_access(db,actor,mode)
    codes,days,shared,overrides,_=schedule_targets(db,actor,mode,p)
    try:
        writer_lock(db)
        planned,conflicts=schedule_plan(db,p,codes,days,shared,overrides)
        if conflicts:
            raise HTTPException(409,{'message':'No shifts were added; resolve all conflicts first','conflicts':conflicts})
        created=[persist_new_shift(db,actor,item,commit=False)['emp_shift_code'] for item in planned]
        db.commit()
        return {'created':len(created),'emp_shift_codes':created}
    except Exception:
        db.rollback()
        raise

@router.post('/{mode}/employee-shifts')
@dedicated_history
@authen.employee
def create_shift(mode:Mode,p:ShiftInput,db:Session=Depends(get_db),actor:Employees=None):
    write_access(db,actor,mode);scope(db,actor,mode,p.employee_code);writer_lock(db)
    require_current_or_future(p.work_date)
    return persist_new_shift(db,actor,p)

def persist_new_shift(db,actor,p,*,commit=True):
    data,locations=build(db,p);guard_day_conflict(db,data);guard_work_overlap(db,data);key='D'+p.employee_code+p.work_date.strftime('%d%m%Y')
    n=next_number(db,key)
    code=f'{key}-{n}'
    data.update(emp_shift_code=code,created_by=actor.employee_code)
    t=table(db,'at_emp_shift')
    db.execute(insert(t).values(**typed_values(t,data)))
    after=read(db,code);log(db,actor,code,'CREATED',None,after,p.reason,locations,p.shift_template_code)
    if commit: db.commit()
    return after

class CopyInput(BaseModel):
    employee_code:str=Field(min_length=1,max_length=6)
    work_date:date

@router.post('/{mode}/employee-shifts/{code}/copy')
@dedicated_history
@authen.employee
def copy_shift(mode:Mode,code:str,p:CopyInput,db:Session=Depends(get_db),actor:Employees=None):
    write_access(db,actor,mode);scope(db,actor,mode,p.employee_code);writer_lock(db)
    require_current_or_future(p.work_date)
    source=read(db,code);scope(db,actor,mode,source['employee_code'])
    if source['status']!='ACTIVE':raise HTTPException(409,'Only active shifts can be copied')
    delta=p.work_date-date.fromisoformat(source['work_date'])
    values={k:source[k] for k in CustomShift.model_fields if k in source}
    for k,v in values.items():
        if k.endswith('_at') and v is not None:values[k]=datetime.fromisoformat(str(v))+delta
    payload=ShiftInput(employee_code=p.employee_code,work_date=p.work_date,custom=CustomShift(**values),work_mode=source['work_mode'] or 'ONSITE',checkin_location_id=source['checkin_location_id'],checkout_location_id=source['checkout_location_id'],checkin_location_type=source['checkin_location_type'],checkout_location_type=source['checkout_location_type'],checkin_group_code=source.get('checkin_group_code'),checkout_group_code=source.get('checkout_group_code'),reason=f'Copied shift {code}')
    return persist_new_shift(db,actor,payload)

@router.patch('/{mode}/employee-shifts/{code}')
@dedicated_history
@authen.employee
def edit_shift(mode:Mode,code:str,p:ShiftInput,db:Session=Depends(get_db),actor:Employees=None):
    write_access(db,actor,mode);writer_lock(db);before=read(db,code);scope(db,actor,mode,before['employee_code']);edit_guard(db,before,p.expected_version or p.expected_log_code)
    if p.employee_code!=before['employee_code'] or p.work_date.isoformat()!=before['work_date']:raise HTTPException(422,'Shift identity cannot change')
    for kind in ('checkin','checkout'):
        key=kind+'_group_code'
        if key not in p.model_fields_set and getattr(p,kind+'_location_type',None)=='GROUP_ASSIGNMENT':
            p=p.model_copy(update={key:before.get(key)})
    data,locations=build(db,p);guard_day_conflict(db,data,code);guard_work_overlap(db,data,code);data.pop('employee_code');data.pop('work_date');data.update(updated_by=actor.employee_code)
    t=table(db,'at_emp_shift')
    db.execute(update(t).where(t.c.emp_shift_code==code).values(**typed_values(t,data),updated_at=func.current_timestamp()))
    after=read(db,code);log(db,actor,code,'UPDATED',before,after,p.reason,locations,p.shift_template_code);db.commit();return after

@router.post('/{mode}/employee-shifts/{code}/delete')
@dedicated_history
@authen.employee
def delete_shift(mode:Mode,code:str,p:CancelInput,db:Session=Depends(get_db),actor:Employees=None):
    write_access(db,actor,mode);writer_lock(db);before=read(db,code);scope(db,actor,mode,before['employee_code'])
    require_current_or_future(before['work_date'])
    if before['locked'] or before['status'] not in ('ACTIVE','CANCELLED'):
        raise HTTPException(409,'Employee shift is used or linked')
    if shift_edit_version(before)!=(p.expected_version or p.expected_log_code): raise HTTPException(409,'Shift changed; reload current shift')
    if not p.reason.strip(): raise HTTPException(422,'Deletion reason required')
    try:
        log(db,actor,code,'DELETED',before,None,p.reason.strip())
        t=table(db,'at_emp_shift')
        db.execute(delete(t).where(t.c.emp_shift_code==code))
        db.commit()
    except Exception:
        db.rollback();raise
    return {'emp_shift_code':code,'deleted':True}

# ESS_GROUP_SHIFT_MODE_V1

# ESS_NAMED_SHIFT_GROUP_V1
