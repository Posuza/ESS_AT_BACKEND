"""HR corrections for assigned working sessions; Bangkok local timestamps."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import json
from uuid import uuid4
from sqlalchemy import Integer
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.core.table_registry import get_table
from app.core.at_auditlog import dedicated_history
from sqlalchemy import select, insert, update, Table, MetaData, Date, DateTime, JSON, func, case, or_
from sqlalchemy.orm import Session
from app.api.dependencies.hr import hr_required
from app.core import get_db
from app.core.code_sequences import next_number, writer_lock
from app.models.employees import Employees

router = APIRouter(prefix='/hr/attendance-corrections', tags=['hr_attendance_corrections'])

def table(db,name):
    metadata=db.info.setdefault('hr_tables',MetaData())
    return get_table(db,name)

def rows(db,stmt):
    result=[]
    for raw in db.execute(stmt).mappings():
        row=dict(raw)
        for k,v in row.items():
            if isinstance(v,datetime): row[k]=v.isoformat(sep=' ')
            elif isinstance(v,date): row[k]=v.isoformat()
            elif isinstance(v,(dict,list)): row[k]=json.dumps(v,default=str)
        result.append(row)
    return result

def read(db,name,columns=None,filters=None,order=()):
    t=table(db,name)
    stmt=select(*(t.c[k] for k in columns.split())) if columns else select(t)
    if filters: stmt=stmt.where(*(t.c[k]==v for k,v in filters.items()))
    if order: stmt=stmt.order_by(*(t.c[k.lstrip('-')].desc() if k.startswith('-') else t.c[k] for k in order))
    return rows(db,stmt)

def write(db,name,data,filters=None):
    t=table(db,name)
    values={}
    for k,v in data.items():
        typ=t.c[k].type
        if isinstance(v,str):
            if isinstance(typ,DateTime): v=datetime.fromisoformat(v)
            elif isinstance(typ,Date): v=date.fromisoformat(v)
            elif isinstance(typ,JSON): v=json.loads(v)
        values[k]=v
    stmt=insert(t) if filters is None else update(t).where(*(t.c[k]==v for k,v in filters.items()))
    return db.execute(stmt.values(**values))

def audit(db,code,shift,employee,action,before,after,reason,who,t):
    logs=table(db,'at_time_record_log')
    key={} if isinstance(logs.c.time_record_log_code.type,Integer) else {'time_record_log_code':uuid4().hex}
    return write(db,'at_time_record_log',dict(**key,time_record_code=code,emp_shift_code=shift,employee_code=employee,action=action,before_data=json.dumps(before,default=str,ensure_ascii=False) if before is not None else None,after_data=json.dumps(after,default=str,ensure_ascii=False),change_reason=reason,changed_by=who,changed_at=t))

def recorded_plan(db,record):
    return recorded_attendance_plan(db,record['time_record_code'],record['employee_code'],
        date.fromisoformat(str(record['work_date'])),record['emp_shift_code'])

def require_recorded_work(db,record):
    plan=recorded_plan(db,record)
    if not plan or plan.day_type!='WORK':
        raise HTTPException(409,'Recorded WORK snapshot required')
    return plan

def now():
    return datetime.now(ZoneInfo('Asia/Bangkok')).replace(tzinfo=None)

def stamp(v):
    if not v: return None
    try: d = datetime.fromisoformat(v)
    except ValueError: raise HTTPException(422, 'Invalid date/time')
    if d.tzinfo is not None: raise HTTPException(422, 'Use Bangkok local time without timezone offset')
    if d > now(): raise HTTPException(422, 'Attendance cannot be in the future')
    return d

class Correction(BaseModel):
    # ESS_HR_RECORD_ONLY_V1
    expected_updated_at: str | None = None
    checkin_remark: str | None = Field(default=None, max_length=255)
    checkout_remark: str | None = Field(default=None, max_length=255)
    checkin: str | None = None
    checkout: str | None = None
    expected_checkin: str | None = None
    expected_checkout: str | None = None
    expected_record_code: str | None = None
    reason: str = Field(min_length=3, max_length=1000)

@router.get('/employees/{employee_code}')
@hr_required(parameter="actor")
def list_sessions(employee_code: str, from_date: date, to_date: date, db: Session=Depends(get_db), actor: Employees=None):
    if to_date < from_date or (to_date-from_date).days > 92: raise HTTPException(422,'Select at most 93 days')
    result=[]
    r=table(db,'at_time_record')
    records=rows(db,select(r).where(r.c.employee_code==employee_code,r.c.work_date.between(from_date,to_date)))
    by_code={record['emp_shift_code']:record for record in records if record['emp_shift_code']}
    seen=set()
    def append(data,record):
        item={key:data.get(key) for key in ('emp_shift_code','work_date','shift_name','shift_type','planned_start_at','planned_end_at')}
        for key in ('time_record_code','checkin','checkout','is_active','is_deleted','updated_at','checkin_remark','checkout_remark'):
            item[key]=record.get(key) if record else None
        item['is_void']=int(bool(record and not record['is_active']))
        result.append(item)
    for offset in range((to_date-from_date).days+1):
        day=from_date+timedelta(days=offset)
        for plan in published_plans(db,employee_code,day):
            record=by_code.get(plan.schedule_session_id)
            data=plan.snapshot
            if record:
                frozen=recorded_plan(db,record)
                data=frozen.snapshot if frozen else data
                seen.add(record['time_record_code'])
            append(data,record)
    for record in records:
        if record['time_record_code'] in seen: continue
        frozen=recorded_plan(db,record)
        append(frozen.snapshot if frozen else dict(record,shift_type=record.get('planned_day_type')),record)
    result.sort(key=lambda item:(str(item['work_date']),str(item['planned_start_at'] or '')))
    for item in result: item["void_enabled"] = void_enabled()
    return result

@router.get('/shifts/{shift_code}/history')
@hr_required(parameter="actor")
def history(shift_code: str, db: Session=Depends(get_db), actor: Employees=None):
    return read(db,'at_time_record_log',filters=dict(emp_shift_code=shift_code),order=('-changed_at','-time_record_log_code'))

@router.post('/shifts/{shift_code}')
@dedicated_history
@hr_required(parameter="actor")
def correct(shift_code: str, body: Correction, db: Session=Depends(get_db), actor: Employees=None):
    r,events,final=full_snapshot(db,shift_code)
    if any(r[k]!=v for k,v in [('time_record_code',body.expected_record_code),('checkin',body.expected_checkin),('checkout',body.expected_checkout),('updated_at',body.expected_updated_at)]): raise HTTPException(409,'Record changed. Reload before editing.')
    fields=body.model_fields_set if hasattr(body,'model_fields_set') else body.__fields_set__
    def punch(d,ts):
        return FullPunch(timestamp=ts,location_type=r[d+'_location_type'],location_id=r[d+'_location_id'],location_assignment_code=r[d+'_location_assignment_code'],location_status=r[d+'_location_status'],lat=r[d+'_lat'],lng=r[d+'_lng'],remark=getattr(body,d+'_remark') if d+'_remark' in fields else r[d+'_remark'])
    out=punch('checkout',body.checkout) if r['checkout'] or body.checkout else None
    result=full_correct(shift_code,FullCorrection(expected_version=full_version(r,events),checkin=punch('checkin',body.checkin),checkout=out,reason=body.reason),db,actor)
    return result['record']


# ESS_HR_VOID_LIFECYCLE_V1
import os

def void_enabled():
    return os.environ.get('ESS_ATTENDANCE_VOID_ENABLED', '').strip() == '1'

class LifecycleCorrection(BaseModel):
    action: str
    expected_record_code: str
    expected_is_void: int
    expected_checkin: str | None = None
    expected_checkout: str | None = None
    expected_updated_at: str | None = None
    reason: str = Field(min_length=3, max_length=1000)

@router.post('/shifts/{shift_code}/lifecycle')
@dedicated_history
@hr_required(parameter="actor")
def lifecycle(shift_code: str, body: LifecycleCorrection, db: Session=Depends(get_db), actor: Employees=None):
    if not void_enabled():
        raise HTTPException(503, 'Attendance cancellation is not enabled')
    reason=body.reason.strip()
    if len(reason)<3 or body.action != 'VOID' or body.expected_is_void not in (0,1):
        raise HTTPException(422, 'Invalid action or correction reason')
    try:
        # Same writer-lock mechanism as correct(); no sequence is consumed.
        writer_lock(db)
        found=read(db,'at_time_record',filters=dict(emp_shift_code=shift_code))
        if len(found)!=1: raise HTTPException(409,'Exactly one linked attendance record required')
        old=found[0]
        old['is_void']=int(not old['is_active'])
        require_recorded_work(db,old)
        if any(old[k]!=v for k,v in [('time_record_code',body.expected_record_code),('is_void',body.expected_is_void),('checkin',body.expected_checkin),('checkout',body.expected_checkout),('updated_at',body.expected_updated_at)]):
            raise HTTPException(409,'Record changed. Reload before continuing.')
        if old['is_deleted']: raise HTTPException(409,'Record already deleted')
        who=actor.employee_code; t=now().strftime('%Y-%m-%d %H:%M:%S.%f')
        snapshot,events,final=full_snapshot(db,shift_code)
        before=dict(snapshot,final_checkout=final,checkout_events=events)
        result=write(db,'at_time_record',dict(is_active=0,is_deleted=1,updated_by=who,updated_at=t),dict(time_record_code=old['time_record_code'],is_deleted=0))
        if result.rowcount!=1: raise HTTPException(409,'Record changed')
        sync_attendance_lifecycle(db,old['time_record_code'])
        persisted, persisted_events, persisted_final=full_snapshot(db,shift_code)
        after=dict(persisted,final_checkout=persisted_final,checkout_events=persisted_events)
        audit(db,old['time_record_code'],shift_code,old['employee_code'],body.action,before,after,reason,who,t)
        db.commit()
        return after
    except Exception:
        db.rollback()
        raise

# ESS_HR_EVIDENCE_OT_V1
from types import SimpleNamespace
from app.services.attendance_overtime import calculate_snapshot_overtime_minutes
from app.services.attendance_persistence import recorded_attendance_plan
from app.services.scheduling.attendance_schedule import published_plans
from app.services.attendance_report_status import attendance_flags


class HRPlanEdit(BaseModel):
    planned_work_mode: str
    planned_start_at: str
    planned_end_at: str
    planned_overtime_mode: str
    planned_overtime_start_at: str | None = None
    planned_overtime_end_at: str | None = None


def hr_plan_values(plan, day):
    if plan.planned_work_mode not in ('ONSITE','WFH') or plan.planned_overtime_mode not in ('NONE','FIXED','ADDITIONAL'):
        raise HTTPException(422,'Invalid work or overtime mode')
    a,b=stamp(plan.planned_start_at),stamp(plan.planned_end_at)
    if not a or not b or a.date()!=day or b<=a or b-a>timedelta(hours=24):
        raise HTTPException(422,'Invalid planned work interval')
    x,y=stamp(plan.planned_overtime_start_at),stamp(plan.planned_overtime_end_at)
    if plan.planned_overtime_mode=='FIXED':
        if not x or not y or x<b or y<=x or y-a>timedelta(hours=48) or x.date() not in (day,day+timedelta(days=1)):
            raise HTTPException(422,'Invalid fixed overtime interval')
        # Existing OT calculator accepts clock times and derives the day from shift end.
        expected=datetime.combine(day,x.time())
        if expected<b: expected+=timedelta(days=1)
        if expected!=x or y-x>timedelta(hours=24): raise HTTPException(422,'OT interval cannot be represented by attendance engine')
    elif x or y: raise HTTPException(422,'Only fixed overtime accepts explicit start/end')
    def fmt(v):return v.strftime('%Y-%m-%d %H:%M:%S') if v else None
    return dict(planned_work_mode=plan.planned_work_mode,planned_start_at=fmt(a),planned_end_at=fmt(b),planned_overtime_mode=plan.planned_overtime_mode,planned_overtime_start_at=fmt(x),planned_overtime_end_at=fmt(y))

class AttendancePreview(BaseModel):
    plan: HRPlanEdit | None = None
    checkin: str | None = None
    checkout: str | None = None
    expected_record_code: str

@router.post('/shifts/{shift_code}/preview')
@hr_required(parameter="actor")
def preview_attendance(shift_code: str, body: AttendancePreview, db: Session=Depends(get_db), actor: Employees=None):
    record,_,_=full_snapshot(db,shift_code)
    if not record['is_active'] or record['is_deleted'] or record['time_record_code']!=body.expected_record_code:
        raise HTTPException(409,'Existing active attendance required')
    frozen=require_recorded_work(db,record)
    if body.plan is not None:
        raise HTTPException(422,'Change schedule authorization through scheduling, not attendance correction')
    day=date.fromisoformat(str(record['work_date']))
    row=dict(record,actual_checkin=record['checkin'],actual_checkout=record['checkout'],
        grace_in_minutes=(frozen.snapshot or {}).get('grace_in_minutes',0),
        grace_out_minutes=(frozen.snapshot or {}).get('grace_out_minutes',0))
    ci,co=stamp(body.checkin),stamp(body.checkout)
    if not ci or (co and (co<ci or co-ci>timedelta(hours=48))): raise HTTPException(422,'Invalid attendance interval')
    if ci.date()<day-timedelta(days=1) or ci.date()>day+timedelta(days=1) or (co and co.date()>day+timedelta(days=2)):
        raise HTTPException(422,'Timestamp outside shift date range')
    def parse(value): return datetime.fromisoformat(str(value)) if value else None
    original_plan={k:record.get(k) for k in ('planned_start_at','planned_end_at','planned_work_mode','planned_overtime_mode','planned_overtime_start_at','planned_overtime_end_at')}
    proposed_plan=original_plan
    from app.services.scheduling.leave_records import report_leave
    leave=report_leave(db,frozen.snapshot)
    def calculate(a,b,p):
        start=parse(p['planned_start_at']);end=parse(p['planned_end_at']);ot_start=parse(p['planned_overtime_start_at']);ot_end=parse(p['planned_overtime_end_at'])
        rule=SimpleNamespace(start_time=start.time(),end_time=end.time(),crosses_midnight=end.date()>start.date(),grace_in_minutes=row['grace_in_minutes'] or 0,grace_out_minutes=row['grace_out_minutes'] or 0) if start and end else None
        flags,late,early=attendance_flags(work_date=day,shift=rule,checkin=a,checkout=b,work_mode=p['planned_work_mode'],
            expected_work_periods=leave["expected_work_periods"] if leave is not None else None)
        snapshot=frozen.snapshot or {}
        if not snapshot.get('assignment_code'):
            mode=p['planned_overtime_mode']
            snapshot={'ot_type':'FLEXIBLE' if mode=='ADDITIONAL' else mode,
                'flexible_ot_start_at':p['planned_end_at'],
                'overtime_periods':[{'start_at':p['planned_overtime_start_at'],'end_at':p['planned_overtime_end_at']}] if ot_start and ot_end else []}
        minutes=calculate_snapshot_overtime_minutes(work_date=day,checkin=a,checkout=b,snapshot=snapshot)
        return dict(flags=flags,late_minutes=late,early_minutes=early,overtime_minutes=minutes)
    return dict(overtime_mode=proposed_plan['planned_overtime_mode'],overtime_start_at=proposed_plan['planned_overtime_start_at'],overtime_end_at=proposed_plan['planned_overtime_end_at'],original=calculate(row['actual_checkin'],row['actual_checkout'],original_plan),proposed=calculate(ci.isoformat(sep=' '),co.isoformat(sep=' ') if co else None,proposed_plan))

# ESS_FULL_CORRECTION_V1
from app.services.image_storage import ImageStorageService, ImageStorageError
import hashlib

class FullPunch(BaseModel):
    timestamp: str | None = None
    location_type: str | None = None
    location_id: int | None = None
    lat: float | None = None
    lng: float | None = None
    remark: str | None = Field(default=None,max_length=255)
    location_status: str | None = None
    location_assignment_code: str | None = None
    image_action: str = 'keep'
    image_data: str | None = Field(default=None,max_length=14000000)

# ESS_FINAL_SCHEMA_STAGE_V1
LOCATION_TYPES={'SPECIFIED','UNSPECIFIED','GROUP_ASSIGNMENT','OTHER'}
LOCATION_STATES={'NORMAL','WRONG','UNKNOWN'}

def hr_assignment_options(db, employee, day):
    t=table(db,'at_location_assignment')
    day=date.fromisoformat(str(day)[:10])
    if 'employee_code' in t.c:
        site=table(db,'at_site_location')
        return rows(db,select(t.c.assignment_code,site.c.location_id).select_from(t.join(site,t.c.location_code==site.c.location_code)).where(t.c.employee_code==employee,t.c.is_active==1,site.c.is_active==1).order_by(t.c.assignment_code))
    candidates=rows(db,select(t.c.assignment_code,t.c.group_code,t.c.start_date,t.c.end_date,t.c.employee_snapshot).where(t.c.is_active==1,t.c.is_deleted==0,t.c.start_date<=day,t.c.end_date>=day).order_by(t.c.assignment_code))
    result={}
    for row in candidates:
        snapshot=row.pop('employee_snapshot')
        try: members=json.loads(snapshot) if isinstance(snapshot,str) else snapshot
        except (TypeError,ValueError): raise HTTPException(409,'Invalid assignment snapshot')
        if isinstance(members,list) and employee in members: result[row['assignment_code']]=row
    return list(result.values())

def hr_location_values(db, employee, day, p, d, previous=None):
    kind=p.location_type
    if kind not in LOCATION_TYPES: raise HTTPException(422,'Invalid location type')
    status=p.location_status or 'UNKNOWN'
    if status not in LOCATION_STATES: raise HTTPException(422,'Invalid location status')
    assignment=p.location_assignment_code
    if kind=='GROUP_ASSIGNMENT':
        # Preserve a historical association even if its assignment was subsequently cancelled.
        old_same=previous and previous.get(d+'_location_type')==kind and previous.get(d+'_location_assignment_code')==assignment
        if not assignment or (not old_same and assignment not in {a['assignment_code'] for a in hr_assignment_options(db,employee,day)}):
            raise HTTPException(422,'Valid employee location assignment required')
        if not old_same:
            options=hr_assignment_options(db,employee,day)
            matched=next((a for a in options if a['assignment_code']==assignment),None)
            if matched and 'location_id' in matched and p.location_id!=matched['location_id']:
                raise HTTPException(422,'Selected site must match the direct employee location assignment')
    elif assignment is not None: raise HTTPException(422,'Assignment requires GROUP_ASSIGNMENT')
    if p.location_id is not None and not read(db,'at_site_location','location_id',dict(location_id=p.location_id)): raise HTTPException(422,'Invalid actual location')
    if (p.lat is None)!=(p.lng is None) or (p.lat is not None and not (-90<=p.lat<=90 and -180<=p.lng<=180)): raise HTTPException(422,'Invalid coordinate pair')
    # HR assessment is manual, not a claim of GPS verification.
    return {d+'_location_type':kind,d+'_location_id':p.location_id,d+'_location_assignment_code':assignment,d+'_location_status':status,d+'_lat':round(p.lat,6) if p.lat is not None else None,d+'_lng':round(p.lng,6) if p.lng is not None else None,d+'_remark':p.remark}

class FullCorrection(BaseModel):
    plan: HRPlanEdit | None = None
    expected_version: str
    hr_remark: str | None = Field(default=None,max_length=1000)
    checkin: FullPunch
    checkout: FullPunch | None = None
    reason: str = Field(min_length=3,max_length=1000)


def full_snapshot(db, shift_code):
    found=read(db,'at_time_record',filters=dict(emp_shift_code=shift_code))
    if len(found)!=1: raise HTTPException(409,'Exactly one linked attendance record required')
    r=found[0]
    # Parent effective checkout is authoritative; do not select solely by latest timestamp.
    events=read(db,'at_time_checkout',filters=dict(time_record_code=r['time_record_code']),order=('created_at','time_checkout_code'))
    matches=[e for e in events if e['checkout']==r['checkout'] and all(e[k]==r[k] for k in ('checkout_location_type','checkout_location_id','checkout_lat','checkout_lng','checkout_remark')) and e['image_path']==(r['images_checkout_1'] or r['images_checkout_2'])]
    final=matches[0] if len(matches)==1 else None
    return r,events,final

def full_version(r,events):
    return hashlib.sha256(json.dumps([r,events],sort_keys=True,default=str).encode()).hexdigest()

@router.get('/shifts/{shift_code}/full')
@hr_required(parameter="actor")
def full_detail(shift_code: str, db: Session=Depends(get_db), actor: Employees=None):
    r,events,final=full_snapshot(db,shift_code)
    return {'record':r,'version':full_version(r,events),'final_checkout_code':final['time_checkout_code'] if final else None,'checkout_editable':bool(final) or (not r['checkout'] and not events),'locations':read(db,'at_site_location','location_id location_name latitude longitude is_active',order=('location_name',)),'assignments':hr_assignment_options(db,r['employee_code'],r['work_date'])}

def full_image(db,r,direction,data,saved):
    # Existing image validation and public path conventions. Unique new file; no original overwritten.
    image_bytes,extension=ImageStorageService._decode_base64_image(data)
    directory=ImageStorageService._build_relative_directory(work_date=date.fromisoformat(str(r['work_date'])),employee_code=ImageStorageService._validate_employee_code(r['employee_code']),time_record_id=ImageStorageService._validate_time_record_id(r['time_record_code']),image_type=direction)
    relative=directory/('hr_'+uuid4().hex+extension)
    dest=ImageStorageService.UPLOAD_ROOT/relative
    dest.parent.mkdir(parents=True,exist_ok=True)
    with dest.open('xb') as f:
        saved.append(dest)
        f.write(image_bytes)
    return ImageStorageService._build_public_path(relative)

@router.post('/shifts/{shift_code}/full')
@dedicated_history
@hr_required(parameter="actor")
def full_correct(shift_code: str, body: FullCorrection, db: Session=Depends(get_db), actor: Employees=None):
    reason=body.reason.strip()
    if len(reason)<3: raise HTTPException(422,'Correction reason required')
    saved=[]
    try:
        writer_lock(db) # serialize SQLite writers without consuming IDs
        r,events,final=full_snapshot(db,shift_code)
        if not r['is_active'] or r['is_deleted'] or full_version(r,events)!=body.expected_version: raise HTTPException(409,'Record changed or cancelled; reload')
        require_recorded_work(db,r)
        if body.plan is not None: raise HTTPException(422,'Change schedule authorization through scheduling, not attendance correction')
        a,b=stamp(body.checkin.timestamp),stamp(body.checkout.timestamp if body.checkout else r['checkout'])
        if not a or (b and (b<a or b-a>timedelta(hours=48))): raise HTTPException(422,'Invalid attendance interval')
        day=date.fromisoformat(str(r['work_date']))
        if a.date()<day-timedelta(days=1) or a.date()>day+timedelta(days=1) or (b and b.date()>day+timedelta(days=2)): raise HTTPException(422,'Timestamp outside shift date range')
        adding_checkout=not r['checkout'] and bool(b)
        if r['checkout'] and not b: raise HTTPException(422,'Removing checkout is not supported')
        if adding_checkout and events: raise HTTPException(409,'Historical checkout events require reconciliation')
        ci=a.strftime('%Y-%m-%d %H:%M:%S'); co=b.strftime('%Y-%m-%d %H:%M:%S') if b else None
        tr=table(db,'at_time_record')
        if rows(db,select(tr.c.time_record_code).where(tr.c.employee_code==r['employee_code'],tr.c.time_record_code!=r['time_record_code'],tr.c.is_active==1,tr.c.is_deleted==0,tr.c.checkin.is_not(None),tr.c.checkin<(co or '9999-12-31 23:59:59'),func.coalesce(tr.c.checkout,'9999-12-31 23:59:59')>ci)): raise HTTPException(409,'Attendance overlaps another record')
        changes=hr_plan_values(body.plan,day) if body.plan is not None else {}
        fields=body.model_fields_set if hasattr(body,'model_fields_set') else body.__fields_set__
        if 'hr_remark' in fields: changes['hr_remark']=(body.hr_remark or '').strip() or None
        for direction,punch,ts in [('checkin',body.checkin,ci),('checkout',body.checkout,co)]:
            if ts is None or punch is None: continue
            changes[direction]=ts
            changes.update(hr_location_values(db,r['employee_code'],r['work_date'],punch,direction,r))
            if punch.image_action not in ('keep','replace','remove'): raise HTTPException(422,'Invalid image action')
            if punch.image_action=='replace':
                if not punch.image_data: raise HTTPException(422,'Replacement image required')
                changes['images_'+direction+'_1']=full_image(db,r,direction,punch.image_data,saved); changes['images_'+direction+'_2']=None
            elif punch.image_action=='remove': changes['images_'+direction+'_1']=None;changes['images_'+direction+'_2']=None
        changes={k:v for k,v in changes.items() if r[k]!=v and not (k.endswith('_remark') and not r[k] and not v)}
        if not changes: raise HTTPException(422,'No changes')
        out_changed=any(k=='checkout' or k.startswith(('checkout_','images_checkout_')) for k in changes)
        if out_changed and not final and not adding_checkout: raise HTTPException(409,'Final checkout cannot be uniquely matched; historical events left unchanged')
        who=actor.employee_code;t=now().strftime('%Y-%m-%d %H:%M:%S.%f')
        changes.update(updated_by=who,updated_at=t)
        write(db,'at_time_record',changes,dict(time_record_code=r['time_record_code']))
        if out_changed:
            effective=dict(r,**changes)
            out={k:effective[k] for k in ('checkout','checkout_location_type','checkout_location_id','checkout_lat','checkout_lng','checkout_remark')};out['image_path']=effective['images_checkout_1'] or effective['images_checkout_2'];out.update(checkout_location_status=effective['checkout_location_status'],checkout_location_assignment_code=effective['checkout_location_assignment_code'])
            # Keep GPS accuracy, request identity and original creation metadata.
            if adding_checkout:
                event=TimeCheckout(time_record_code=r['time_record_code'],employee_code=r['employee_code'],work_date=day,created_by=who,created_at=now(),**out)
                stage_checkout(db,event)
                expected_final=event.time_checkout_code
            else:
                res=write(db,'at_time_checkout',out,dict(time_checkout_code=final['time_checkout_code'],time_record_code=r['time_record_code']))
                if res.rowcount!=1: raise HTTPException(409,'Final checkout changed')
                expected_final=final['time_checkout_code']
        sync_attendance_lifecycle(db,r['time_record_code'])
        after,after_events,after_final=full_snapshot(db,shift_code)
        if out_changed and (not after_final or after_final['time_checkout_code']!=expected_final): raise HTTPException(409,'Corrected final checkout would be ambiguous')
        audit(db,r['time_record_code'],shift_code,r['employee_code'],'UPDATE',dict(r,final_checkout=final),dict(after,final_checkout=after_final),reason,who,t)
        db.commit()
        return {'record':after,'version':full_version(after,after_events)}
    except Exception as exc:
        db.rollback()
        for path in saved:
            try: path.unlink(missing_ok=True)
            except OSError: pass
        if isinstance(exc,ImageStorageError): raise HTTPException(422,str(exc)) from exc
        raise

# ESS_HR_METADATA_V1

# ESS_LIFECYCLE_FLAGS_V1

# ESS_LOCATION_OT_V2

# ESS_HR_FULL_PAGE_PLAN_V1

# ESS_HR_CREATE_V1
from app.services.attendance_persistence import stage_checkin, stage_checkout, apply_final_checkout, sync_attendance_lifecycle
from app.models.time_checkout import TimeCheckout
from app.services.scheduling.attendance_schedule import resolve_attendance_plan

class HRCreateAttendance(BaseModel):
    checkin: FullPunch
    checkout: FullPunch | None = None
    reason: str = Field(min_length=3,max_length=1000)
    hr_remark: str | None = Field(default=None,max_length=1000)
    plan: HRPlanEdit | None = None
    expected_version: str

def active_punches(db,employee):
    t=table(db,'at_time_record')
    return rows(db,select(t.c.work_date,t.c.checkin,t.c.checkout).where(t.c.employee_code==employee,t.c.is_active==1,t.c.is_deleted==0,t.c.checkin.is_not(None)))

def hr_create_context(db, shift_code, employee_code=None, work_date=None):
    if not employee_code or not work_date:
        raise HTTPException(422,'employee_code and work_date are required for virtual schedule creation')
    day=work_date
    plan=resolve_attendance_plan(db,employee_code,day,session_id=shift_code)
    if not plan or plan.day_type!='WORK' or not plan.snapshot:
        raise HTTPException(409,'Active WORK schedule required')
    s=dict(plan.snapshot,work_mode=plan.work_mode)
    earliest=s['checkin_open_at'] or s['planned_start_at']
    if day>now().date() or not earliest or datetime.fromisoformat(str(earliest))>now(): raise HTTPException(422,'Shift is not yet eligible for attendance')
    if read(db,'at_time_record','time_record_code',dict(emp_shift_code=shift_code)): raise HTTPException(409,'Attendance already exists, including deleted history')
    plan=resolve_attendance_plan(db,s['employee_code'],day,session_id=shift_code)
    if not plan or not plan.snapshot: raise HTTPException(409,'Active employee and working shift required')
    r=dict(employee_code=s['employee_code'],work_date=str(day),emp_shift_code=shift_code,emp_shift_log_code=plan.snapshot['emp_shift_log_code'],planned_day_type='WORK',planned_work_mode=s['work_mode'],planned_start_at=s['planned_start_at'],planned_end_at=s['planned_end_at'],planned_overtime_mode=s['overtime_mode'],planned_overtime_start_at=s['overtime_start_at'],planned_overtime_end_at=s['overtime_end_at'])
    return s,r,full_version(s,[plan.snapshot])

@router.get('/shifts/{shift_code}/create')
@hr_required(parameter="actor")
def hr_create_detail(shift_code: str, employee_code: str, work_date: date, db: Session=Depends(get_db), actor: Employees=None):
    s,r,version=hr_create_context(db,shift_code,employee_code,work_date)
    return dict(record=r,version=version,checkout_editable=True,final_checkout_code=None,locations=read(db,'at_site_location','location_id location_name latitude longitude is_active',order=('location_name',)),assignments=hr_assignment_options(db,r['employee_code'],r['work_date']))

def hr_create_punch(db,s,p,d,ts):
    if p.image_action not in ('keep','replace','remove') or (p.image_action=='replace' and not p.image_data): raise HTTPException(422,'Invalid image action')
    return {d:ts,**hr_location_values(db,s['employee_code'],s['work_date'],p,d)}

@router.post('/shifts/{shift_code}/create')
@dedicated_history
@hr_required(parameter="actor")
def hr_create_attendance(shift_code: str, body: HRCreateAttendance, employee_code: str, work_date: date, db: Session=Depends(get_db), actor: Employees=None):
    saved=[]
    try:
        reason=body.reason.strip()
        if len(reason)<3: raise HTTPException(422,'Creation reason required')
        writer_lock(db)
        s,r,version=hr_create_context(db,shift_code,employee_code,work_date)
        if version!=body.expected_version: raise HTTPException(409,'Shift changed; reload')
        day=date.fromisoformat(r['work_date']);a=stamp(body.checkin.timestamp);b=stamp(body.checkout.timestamp) if body.checkout else None
        if not a or (b and (b<a or b-a>timedelta(hours=48))): raise HTTPException(422,'Invalid attendance interval')
        if not day-timedelta(days=1)<=a.date()<=day+timedelta(days=1) or (b and b.date()>day+timedelta(days=2)): raise HTTPException(422,'Timestamp outside shift date range')
        ci=a.strftime('%Y-%m-%d %H:%M:%S');co=b.strftime('%Y-%m-%d %H:%M:%S') if b else None
        if read(db,'at_time_record','time_record_code',dict(employee_code=r['employee_code'],work_date=day,emp_shift_code=None,is_active=1,is_deleted=0)): raise HTTPException(409,'Unlinked historical attendance requires reconciliation')
        # Parse existing timestamps rather than comparing mixed legacy clock and datetime strings.
        for old in active_punches(db,r['employee_code']):
            def parse_old(v):
                if not v:return None
                v=str(v);return datetime.fromisoformat(str(old['work_date'])+' '+v if len(v)<=8 else v)
            try:
                start,end=parse_old(old['checkin']),parse_old(old['checkout'])
                if end and end<start: end+=timedelta(days=1)
            except (ValueError,TypeError): raise HTTPException(409,'Existing attendance time requires reconciliation')
            if start<(b or datetime.max) and (end or datetime.max)>a: raise HTTPException(409,'Attendance overlaps another record')
        if body.plan is not None: raise HTTPException(422,'Change schedule authorization through scheduling, not attendance correction')
        r.update(hr_create_punch(db,s,body.checkin,'checkin',ci))
        out=hr_create_punch(db,s,body.checkout,'checkout',co) if b else None
        if body.checkout and not b: raise HTTPException(422,'Checkout timestamp required')
        who=actor.employee_code
        r.update(work_date=day,created_by=who,updated_by=who,hr_remark=body.hr_remark,created_at=now(),updated_at=now())
        for k in ('planned_start_at','planned_end_at','planned_overtime_start_at','planned_overtime_end_at'):
            if r[k]:r[k]=datetime.fromisoformat(str(r[k]))
        record=stage_checkin(db,r)
        identity=dict(work_date=str(day),employee_code=r['employee_code'],time_record_code=record.time_record_code)
        if body.checkin.image_action=='replace':record.images_checkin_1=full_image(db,identity,'checkin',body.checkin.image_data,saved)
        if out:
            event=TimeCheckout(time_record_code=record.time_record_code,employee_code=r['employee_code'],work_date=day,created_by=who,created_at=now(),**out)
            stage_checkout(db,event)
            if body.checkout.image_action=='replace':event.image_path=full_image(db,identity,'checkout',body.checkout.image_data,saved)
            apply_final_checkout(record,event,who)
            sync_attendance_lifecycle(db,record.time_record_code)
        db.flush()
        after,events,final=full_snapshot(db,shift_code)
        if out and not final:raise HTTPException(409,'Final checkout synchronization failed')
        audit(db,record.time_record_code,shift_code,r['employee_code'],'CREATE',None,dict(after,final_checkout=final,source='HR_MANUAL'),reason,who,now())
        db.commit()
        return dict(record=after,version=full_version(after,events))
    except Exception as exc:
        db.rollback()
        for path in saved:
            try:path.unlink(missing_ok=True)
            except OSError:pass
        if isinstance(exc,ImageStorageError):raise HTTPException(422,str(exc)) from exc
        raise

