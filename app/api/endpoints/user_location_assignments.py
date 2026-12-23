# ESS_REDUCED_LOCATION_V1
from datetime import date, datetime
from zoneinfo import ZoneInfo
import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.core.table_registry import get_table
from app.core.at_auditlog import dedicated_history
from sqlalchemy import Integer, select, insert, update, delete, Table, MetaData, Date, DateTime, JSON, func
from sqlalchemy.orm import Session
from app.api.dependencies.employee import employee_required
from app.api.dependencies.hr import hr_required
from app.api.dependencies.team import team_required
from app.api.dependencies.admin import admin_required
from app.core import get_db
from app.core.code_sequences import next_number, writer_lock
from app.models.employees import Employees
from app.models.roles import Role



router = APIRouter()
def table(db,name):
    return get_table(db,name)

def rows(db,stmt):
    result=[dict(r) for r in db.execute(stmt).mappings()]
    for row in result:
        for key,value in row.items():
            if isinstance(value,(date,datetime)): row[key]=value.isoformat()
            elif isinstance(value,(dict,list)): row[key]=json.dumps(value,ensure_ascii=False,default=str)
    return result

def read(db,name,columns=None,filters=None,order=(),distinct=False):
    t=table(db,name)
    stmt=select(*(t.c[k] for k in columns.split())) if columns else select(t)
    if filters: stmt=stmt.where(*(t.c[k]==v for k,v in filters.items()))
    if distinct: stmt=stmt.distinct()
    if order: stmt=stmt.order_by(*(t.c[k.lstrip('-')].desc() if k.startswith('-') else t.c[k] for k in order))
    return rows(db,stmt)

def put(db,name,values,filters=None):
    t=table(db,name)
    data={}
    for key,value in values.items():
        typ=t.c[key].type
        if isinstance(value,str):
            if isinstance(typ,DateTime): value=datetime.fromisoformat(value)
            elif isinstance(typ,Date): value=date.fromisoformat(value)
            elif isinstance(typ,JSON): value=json.loads(value)
        data[key]=value
    stmt=insert(t) if filters is None else update(t).where(*(t.c[k]==v for k,v in filters.items()))
    return db.execute(stmt.values(**data))

# ESS_LOCATION_ORG_SCOPE_V3
from app.services.management_capabilities import team_employee_codes


def check_members(db,actor,codes,*,allowed_employee_codes=frozenset()):
    allowed=allowed_employee_codes
    if allowed is not None and (not codes or not set(codes)<=allowed):
        raise HTTPException(403,'Employee outside your organizational scope')

def group_members_for_scope(db,code):
    records=read(db,'at_user_group','employee_code is_deleted',dict(group_code=code))
    current={r['employee_code'] for r in records if not r['is_deleted']}
    return current or {r['employee_code'] for r in records}

def assignment_members_for_scope(db,code):
    members=set()
    for r in read(db,'at_location_assignment','employee_snapshot',dict(assignment_code=code)):
        try:
            values=json.loads(r['employee_snapshot'])
            if not isinstance(values,list) or any(not isinstance(v,str) for v in values): raise ValueError()
            members.update(values)
        except (ValueError,TypeError):
            raise HTTPException(403,'Invalid assignment membership snapshot')
    return members

def group_visible(db,actor,code,*,allowed_employee_codes=frozenset()):
    allowed=allowed_employee_codes
    if allowed is None: return True
    members=group_members_for_scope(db,code)
    return bool(members) and members<=allowed

def group_readable(db,actor,code,*,allowed_employee_codes=frozenset()):
    return group_visible(db,actor,code,allowed_employee_codes=allowed_employee_codes)

def check_group(db,actor,code,*,allowed_employee_codes=frozenset()):
    if not group_visible(db,actor,code,allowed_employee_codes=allowed_employee_codes): raise HTTPException(403,'Group outside your organizational scope')

def assignment_visible(db,actor,a,*,allowed_employee_codes=frozenset()):
    allowed=allowed_employee_codes
    if allowed is None: return True
    members=assignment_members_for_scope(db,a['assignment_code'])
    return bool(members) and members<=allowed and group_visible(db,actor,a['group_code'],allowed_employee_codes=allowed_employee_codes)

def check_assignment(db,actor,code,*,allowed_employee_codes=frozenset()):
    a=assignment(db,code)
    if not assignment_visible(db,actor,a,allowed_employee_codes=allowed_employee_codes): raise HTTPException(403,'Assignment outside your organizational scope')
    return a

def check_history_scope(db,actor,code,*,allowed_employee_codes=frozenset()):
    allowed=allowed_employee_codes
    if allowed is None: return
    if code.startswith('UG'):
        check_group(db,actor,code,allowed_employee_codes=allowed_employee_codes)
        members={r['employee_code'] for r in read(db,'at_user_group','employee_code',dict(group_code=code))}
        for r in read(db,'at_location_assignment','assignment_code',dict(group_code=code),distinct=True):
            members.update(assignment_members_for_scope(db,r['assignment_code']))
    elif code.startswith('LA'):
        check_assignment(db,actor,code,allowed_employee_codes=allowed_employee_codes)
        members=assignment_members_for_scope(db,code)
    else: raise HTTPException(403,'History outside your organizational scope')
    # Historical membership edits may contain people no longer in scope.
    for r in read(db,'at_location_assignment_log','before_data after_data',dict(entity_code=code)):
        for key in ('before_data','after_data'):
            if not r[key]: continue
            try:
                obj=json.loads(r[key])
                if not isinstance(obj,dict): raise ValueError()
                for field in ('employee_codes','employee_snapshot'):
                    if field not in obj: continue
                    values=obj[field]
                    if isinstance(values,str): values=json.loads(values)
                    if not isinstance(values,list) or any(not isinstance(v,str) for v in values): raise ValueError()
                    members.update(values)
            except (ValueError,TypeError): raise HTTPException(403,'Historical scope cannot be verified')
    if not members<=allowed: raise HTTPException(403,'Historical members outside your organizational scope')

def allocate(db,p):
    return f'{p}{next_number(db,p)}'
def reason(s):
    if not s.strip(): raise HTTPException(422,"Reason required")
    return s.strip()
def audit(db,actor,code,action,before,after,why):
    h=table(db,'at_location_assignment_log')
    key={} if isinstance(h.c.log_code.type,Integer) else {'log_code':allocate(db,'LL')}
    put(db,'at_location_assignment_log',dict(**key,entity_code=code,action=action,before_data=json.dumps(before,ensure_ascii=False,default=str) if before is not None else None,after_data=json.dumps(after,ensure_ascii=False,default=str) if after is not None else None,reason=reason(why),changed_by=actor.employee_code))
class Group(BaseModel):
    name:str=Field(min_length=1,max_length=150)
    employee_codes:list[str]=Field(min_length=1,max_length=1000)
    reason:str=Field(min_length=1,max_length=1000)
class Assignment(BaseModel):
    permission_status:str=Field(default="NORMAL",pattern="^(NORMAL|ABNORMAL|TEMPORARY|SPECIAL)$")
    group_code:str
    start_date:date
    end_date:date
    location_codes:list[str]=Field(min_length=1,max_length=500)
    employee_codes:list[str]|None=Field(default=None,min_length=1,max_length=1000)
    reason:str=Field(min_length=1,max_length=1000)
class Cancel(BaseModel):
    reason:str=Field(min_length=1,max_length=1000)
def group(db,c):
    r=read(db,'at_user_group',filters=dict(group_code=c),order=('employee_code',))
    if not r: raise HTTPException(404,"Group not found")
    return dict(r[0],name=r[0]['group_name'],is_active=int(any(x['is_active'] and not x['is_deleted'] for x in r)),employee_codes=[x['employee_code'] for x in r if x['is_active'] and not x['is_deleted']])
def assignment(db,c):
    r=read(db,'at_location_assignment',filters=dict(assignment_code=c),order=('location_code',))
    if not r: raise HTTPException(404,"Assignment not found")
    return dict(r[0],permission_status=r[0]['status'],is_cancelled=r[0]['is_deleted'],location_codes=[x['location_code'] for x in r],employee_codes=json.loads(r[0]['employee_snapshot']))
def validate_employees(db,codes):
    for c in codes:
        if not read(db,'employees','employee_code',dict(employee_code=c,is_active=1)): raise HTTPException(422,"Invalid or inactive employee: "+c)
def validate_locations(db,codes):
    for code in codes:
        if not read(db,'at_site_location','location_code',dict(location_code=code,is_active=1)): raise HTTPException(422,"Invalid or inactive location: "+code)
def groups(db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):

    return [group(db,r['group_code']) for r in read(db,'at_user_group','group_code',filters=dict(is_deleted=0),order=('group_code',),distinct=True) if group_visible(db,actor,r['group_code'],allowed_employee_codes=allowed_employee_codes)]
def employees(db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):

    allowed=allowed_employee_codes
    return [r for r in read(db,'employees','employee_code first_name last_name',dict(is_active=1),order=('employee_code',)) if allowed is None or r["employee_code"] in allowed]
def create_group(payload:Group,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason); writer_lock(db)
    codes=sorted(set(payload.employee_codes)); check_members(db,actor,codes,allowed_employee_codes=allowed_employee_codes); validate_employees(db,codes); c=allocate(db,'UG')
    if not payload.name.strip(): raise HTTPException(422,"Name required")
    for e in codes: put(db,'at_user_group',dict(group_code=c,group_name=payload.name.strip(),employee_code=e,created_by=actor.employee_code))
    result=group(db,c); audit(db,actor,c,'CREATE_GROUP',None,result,payload.reason); db.commit(); return result
def update_group(code:str,payload:Group,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason)
    # Acquire SQLite writer lock before reading the before-image.
    writer_lock(db)
    check_group(db,actor,code,allowed_employee_codes=allowed_employee_codes); check_members(db,actor,[r["employee_code"] for r in read(db,'at_user_group','employee_code',dict(group_code=code))],allowed_employee_codes=allowed_employee_codes); before=group(db,code); codes=sorted(set(payload.employee_codes)); check_members(db,actor,codes,allowed_employee_codes=allowed_employee_codes); validate_employees(db,codes)
    if not payload.name.strip(): raise HTTPException(422,"Name required")
    if not before['is_active']: raise HTTPException(409,'Inactive group')
    put(db,'at_user_group',dict(group_name=payload.name.strip(),is_deleted=1,is_active=0,updated_by=actor.employee_code,updated_at=func.current_timestamp()),dict(group_code=code))
    for e in codes:
        keys=dict(group_code=code,employee_code=e)
        if read(db,'at_user_group','employee_code',keys):
            put(db,'at_user_group',dict(is_deleted=0,is_active=1,updated_by=actor.employee_code,updated_at=func.current_timestamp()),keys)
        else: put(db,'at_user_group',dict(**keys,group_name=payload.name.strip(),created_by=actor.employee_code))
    after=group(db,code); audit(db,actor,code,'UPDATE_GROUP',before,after,payload.reason); db.commit(); return after
def assignments(db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    today=datetime.now(ZoneInfo('Asia/Bangkok')).date().isoformat()
    result=[]
    for r in read(db,'at_location_assignment','assignment_code start_date',order=('-start_date','assignment_code'),distinct=True):
        a=assignment(db,r['assignment_code']);
        if not assignment_visible(db,actor,a,allowed_employee_codes=allowed_employee_codes): continue
        a['status']='CANCELLED' if a['is_cancelled'] else 'UPCOMING' if today<a['start_date'] else 'EXPIRED' if today>a['end_date'] else 'ACTIVE'; result.append(a)
    return result
def assignment_employee_codes(db,actor,payload,g,default,*,allowed_employee_codes=frozenset()):
    codes=sorted(set(default if payload.employee_codes is None else payload.employee_codes))
    if not g['is_active'] or not codes or not set(codes)<=set(g['employee_codes']):
        raise HTTPException(422,'Select active members of the assigned group')
    check_members(db,actor,codes,allowed_employee_codes=allowed_employee_codes)
    validate_employees(db,codes)
    return codes

def create_assignment(payload:Assignment,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason)
    if payload.end_date<payload.start_date: raise HTTPException(422,"Invalid date range")
    writer_lock(db)
    c=allocate(db,'LA'); check_group(db,actor,payload.group_code,allowed_employee_codes=allowed_employee_codes); g=group(db,payload.group_code); codes=sorted(set(payload.location_codes)); validate_locations(db,codes); members=assignment_employee_codes(db,actor,payload,g,g['employee_codes'],allowed_employee_codes=allowed_employee_codes)
    if not g['is_active'] or not g['employee_codes']: raise HTTPException(422,"Inactive or empty group")
    for code in codes: put(db,'at_location_assignment',dict(assignment_code=c,group_code=payload.group_code,location_code=code,start_date=payload.start_date,end_date=payload.end_date,status=payload.permission_status,created_by=actor.employee_code,employee_snapshot=json.dumps(members)))
    result=assignment(db,c); audit(db,actor,c,'CREATE_ASSIGNMENT',None,result,payload.reason); db.commit(); return result
def cancel_assignment(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason)
    writer_lock(db)
    before=check_assignment(db,actor,code,allowed_employee_codes=allowed_employee_codes)
    if before['is_cancelled']: raise HTTPException(409,"Already cancelled")
    put(db,'at_location_assignment',dict(is_active=0,is_deleted=1,updated_by=actor.employee_code,updated_at=func.current_timestamp()),dict(assignment_code=code))
    after=assignment(db,code); audit(db,actor,code,'CANCEL_ASSIGNMENT',before,after,payload.reason); db.commit(); return after
def history(code:str,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):

    check_history_scope(db,actor,code,allowed_employee_codes=allowed_employee_codes)
    return read(db,'at_location_assignment_log',filters=dict(entity_code=code),order=('-changed_at','-log_code'))
def permissions(employee_code:str,day:date,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    check_members(db,actor,[employee_code],allowed_employee_codes=allowed_employee_codes); validate_employees(db,[employee_code])
    from app.services.attendance_group_gate import selected_group_rows, SUPPORTED_LOCATION_STATUSES
    candidates=selected_group_rows(db,employee_code,day)
    ids={site for _,site,st in candidates if st in SUPPORTED_LOCATION_STATUSES}
    return [dict(r,allowed=r['location_id'] in ids) for r in read(db,'at_site_location','location_id location_code location_name',dict(is_active=1),order=('location_name',))]

def delete_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason)
    writer_lock(db)
    check_group(db,actor,code,allowed_employee_codes=allowed_employee_codes)
    check_members(db,actor,[r["employee_code"] for r in read(db,'at_user_group','employee_code',dict(group_code=code))],allowed_employee_codes=allowed_employee_codes)
    before=group(db,code)
    if not read(db,'at_user_group','employee_code',dict(group_code=code,is_deleted=0)):
        raise HTTPException(404,"Group not found")
    today=datetime.now(ZoneInfo('Asia/Bangkok')).date()
    t=table(db,'at_location_assignment')
    connected=db.execute(select(t.c.assignment_code).where(t.c.group_code==code,t.c.is_active==1,t.c.is_deleted==0,t.c.end_date>=today).limit(1)).first()
    if connected:
        raise HTTPException(409,"กลุ่มนี้ยังมีการกำหนดสิทธิ์สถานที่ กรุณายกเลิกสิทธิ์สถานที่ทั้งหมดก่อนลบกลุ่ม")
    put(db,'at_user_group',dict(is_active=0,is_deleted=1,updated_by=actor.employee_code,updated_at=func.current_timestamp()),dict(group_code=code))
    after=group(db,code)
    audit(db,actor,code,'DELETE_GROUP',before,after,payload.reason)
    db.commit()
    return {"group_code":code,"is_deleted":True}

def deactivate_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason)
    writer_lock(db)
    check_group(db,actor,code,allowed_employee_codes=allowed_employee_codes); check_members(db,actor,[r["employee_code"] for r in read(db,'at_user_group','employee_code',dict(group_code=code))],allowed_employee_codes=allowed_employee_codes); before=group(db,code)
    if not before['is_active']: raise HTTPException(409,'Already inactive')
    put(db,'at_user_group',dict(is_active=0,updated_by=actor.employee_code,updated_at=func.current_timestamp()),dict(group_code=code))
    after=group(db,code); audit(db,actor,code,'DEACTIVATE_GROUP',before,after,payload.reason); db.commit(); return after

def update_user_location_assignment(code:str,payload:Assignment,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason)
    today=datetime.now(ZoneInfo('Asia/Bangkok')).date()
    # ESS_ACTIVE_ASSIGNMENT_EDIT_V1
    if payload.end_date<payload.start_date or payload.end_date<today: raise HTTPException(422,'Invalid or expired date range')
    writer_lock(db)
    before=check_assignment(db,actor,code,allowed_employee_codes=allowed_employee_codes)
    if before['is_cancelled'] or before['end_date']<str(today): raise HTTPException(409,'Cancelled or expired assignments cannot be edited')
    if before['start_date']<=str(today):
        if str(payload.start_date)!=before['start_date']: raise HTTPException(422,'An active assignment start date cannot be changed')
    elif payload.start_date<today: raise HTTPException(422,'Start date cannot be in the past')
    if payload.group_code!=before['group_code']: raise HTTPException(422,'Group cannot be changed; create a new assignment')
    codes=sorted(set(payload.location_codes)); validate_locations(db,codes)
    members=assignment_employee_codes(db,actor,payload,group(db,before['group_code']),before['employee_codes'],allowed_employee_codes=allowed_employee_codes) if payload.employee_codes is not None else before['employee_codes']
    t=table(db,'at_location_assignment')
    db.execute(delete(t).where(t.c.assignment_code==code))
    for location_code in codes: put(db,'at_location_assignment',dict(assignment_code=code,group_code=before['group_code'],location_code=location_code,start_date=payload.start_date,end_date=payload.end_date,status=payload.permission_status,created_by=before['created_by'],created_at=before['created_at'],updated_by=actor.employee_code,updated_at=func.current_timestamp(),employee_snapshot=json.dumps(members)))
    after=assignment(db,code); audit(db,actor,code,'UPDATE_ASSIGNMENT',before,after,payload.reason); db.commit(); return after


# Individual location rules retain the existing assignment-code audit model.
class IndividualRule(BaseModel):
    location_code:str
    employee_code:str
    start_date:date
    end_date:date
    permission_status:str=Field(pattern="^(NORMAL|ABNORMAL|TEMPORARY|SPECIAL)$")
    source_code:str|None=None
    enabled:bool=True

class IndividualRules(BaseModel):
    rules:list[IndividualRule]=Field(max_length=500)
    name:str|None=Field(default=None,min_length=1,max_length=150)
    reason:str=Field(min_length=1,max_length=1000)

def save_individual_rules(group_code:str,payload:IndividualRules,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason); writer_lock(db)
    check_group(db,actor,group_code,allowed_employee_codes=allowed_employee_codes)
    g=group(db,group_code)
    if not g['is_active']: raise HTTPException(409,'Inactive group')
    if payload.name is not None:
        name=payload.name.strip()
        if not name: raise HTTPException(422,'Name required')
        if name!=g['name']:
            check_members(db,actor,[r['employee_code'] for r in read(db,'at_user_group','employee_code',dict(group_code=group_code))],allowed_employee_codes=allowed_employee_codes)
            put(db,'at_user_group',dict(group_name=name,updated_by=actor.employee_code,updated_at=func.current_timestamp()),dict(group_code=group_code))
            audit(db,actor,group_code,'UPDATE_GROUP',g,group(db,group_code),payload.reason)
    if not payload.rules and (payload.name is None or payload.name.strip()==g['name']):
        raise HTTPException(422,'No changes')
    today=datetime.now(ZoneInfo('Asia/Bangkok')).date()
    sources={}
    changes={}
    new=[]
    for rule in payload.rules:
        key=(rule.source_code,rule.location_code,rule.employee_code)
        if key in changes: raise HTTPException(422,'Duplicate rule')
        changes[key]=rule
        check_members(db,actor,[rule.employee_code],allowed_employee_codes=allowed_employee_codes)
        if rule.enabled:
            if rule.employee_code not in g['employee_codes']: raise HTTPException(422,'Employee not in group')
            validate_employees(db,[rule.employee_code]); validate_locations(db,[rule.location_code])
            if rule.end_date<rule.start_date or rule.end_date<today: raise HTTPException(422,'Invalid effective dates')
        if rule.source_code:
            if rule.source_code not in sources:
                old=check_assignment(db,actor,rule.source_code,allowed_employee_codes=allowed_employee_codes)
                if old['group_code']!=group_code or old['is_cancelled'] or old['end_date']<str(today): raise HTTPException(409,'Rule is no longer editable')
                sources[rule.source_code]=old
            old=sources[rule.source_code]
            if rule.location_code not in old['location_codes'] or rule.employee_code not in old['employee_codes']: raise HTTPException(409,'Rule changed; reload')
            if rule.enabled and old['start_date']<=str(today) and str(rule.start_date)!=old['start_date']: raise HTTPException(422,'Active start date cannot change')
            if rule.enabled and old['start_date']>str(today) and rule.start_date<today: raise HTTPException(422,'Start date cannot be in the past')
        elif rule.enabled:
            if rule.start_date<today: raise HTTPException(422,'Start date cannot be in the past')
            new.append(rule)
    # Keep old assignment rows for historical references. Replace only the affected
    # assignment batches, carrying every untouched employee/location pair forward.
    for code,old in sources.items():
        put(db,'at_location_assignment',dict(is_active=0,is_deleted=1,updated_by=actor.employee_code,updated_at=func.current_timestamp()),dict(assignment_code=code))
        audit(db,actor,code,'CANCEL_ASSIGNMENT',old,assignment(db,code),payload.reason)
        for location in old['location_codes']:
            for employee in old['employee_codes']:
                rule=changes.get((code,location,employee))
                if rule is None:
                    rule=IndividualRule(location_code=location,employee_code=employee,start_date=old['start_date'],end_date=old['end_date'],permission_status=old['permission_status'])
                if rule.enabled: new.append(rule)
    # Group identical rules to avoid generating unnecessary duplicate rows.
    buckets={}
    for rule in new:
        key=(rule.location_code,rule.start_date,rule.end_date,rule.permission_status)
        buckets.setdefault(key,set()).add(rule.employee_code)
    result=[]
    for (location,start,end,status),members in buckets.items():
        code=allocate(db,'LA')
        put(db,'at_location_assignment',dict(assignment_code=code,group_code=group_code,location_code=location,start_date=start,end_date=end,status=status,created_by=actor.employee_code,employee_snapshot=json.dumps(sorted(members))))
        after=assignment(db,code)
        audit(db,actor,code,'CREATE_ASSIGNMENT',None,after,payload.reason)
        result.append(after)
    db.commit()
    return result


class CreateGroupWithRules(IndividualRules):
    rules:list[IndividualRule]=Field(min_length=1,max_length=500)
    name:str=Field(min_length=1,max_length=150)

def create_group_with_rules(payload:CreateGroupWithRules,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    reason(payload.reason); writer_lock(db)
    today=datetime.now(ZoneInfo('Asia/Bangkok')).date()
    if not payload.name.strip(): raise HTTPException(422,'Name required')
    buckets={}; seen=set()
    for r in payload.rules:
        if not r.enabled or r.source_code: raise HTTPException(422,'Only new enabled rules are accepted')
        if r.start_date<today or r.end_date<r.start_date: raise HTTPException(422,'Invalid effective dates')
        pair=(r.location_code,r.employee_code)
        if pair in seen: raise HTTPException(422,'Duplicate employee-location rule')
        seen.add(pair)
        buckets.setdefault((r.location_code,r.start_date,r.end_date,r.permission_status),set()).add(r.employee_code)
    members=sorted({employee for _,employee in seen})
    check_members(db,actor,members,allowed_employee_codes=allowed_employee_codes); validate_employees(db,members)
    validate_locations(db,sorted({location for location,_ in seen}))
    group_code=allocate(db,'UG')
    for employee in members:
        put(db,'at_user_group',dict(group_code=group_code,group_name=payload.name.strip(),employee_code=employee,created_by=actor.employee_code))
    result=group(db,group_code)
    audit(db,actor,group_code,'CREATE_GROUP',None,result,payload.reason)
    for (location,start,end,status),codes in buckets.items():
        code=allocate(db,'LA')
        put(db,'at_location_assignment',dict(assignment_code=code,group_code=group_code,location_code=location,start_date=start,end_date=end,status=status,created_by=actor.employee_code,employee_snapshot=json.dumps(sorted(codes))))
        audit(db,actor,code,'CREATE_ASSIGNMENT',None,assignment(db,code),payload.reason)
    db.commit()
    return result


# Direct authorization API. Enabled only after target schema is installed.
from app.services.location_authorization import now_bangkok, authorization_status
from sqlalchemy import inspect

def direct_schema(db):
    names = set(inspect(db.connection()).get_table_names())
    if 'at_unassigned_location' not in names or 'employee_code' not in table(db,'at_location_assignment').c:
        raise HTTPException(409, 'Direct location schema migration required')
    if not {'effective_from','effective_to'}.issubset(table(db,'at_unassigned_location').c.keys()):
        raise HTTPException(503, 'Effective location period migration required')
    if 'at_location_assignment_log' not in names or 'entity_type' not in table(db,'at_location_assignment_log').c:
        raise HTTPException(503, 'Dedicated location history migration required')

def direct_log(db, actor, employee, action, before, after):
    outside = action.endswith("_OUTSIDE")
    entity = (after or before or {}).get("unassigned_location_code") if outside else employee
    t = table(db, "at_location_assignment_log")
    db.execute(insert(t).values(
        employee_code=employee, entity_code=entity,
        entity_type="UNASSIGNED" if outside else "REGULAR",
        action=action, before_data=json.dumps(before,ensure_ascii=False,default=str) if before is not None else None,
        after_data=json.dumps(after,ensure_ascii=False,default=str) if after is not None else None,
        changed_by=actor.employee_code, changed_at=now_bangkok()))
    
class DirectLocations(BaseModel):
    location_codes: list[str] = Field(max_length=500)

class OutsideGrant(BaseModel):
    effective_from: datetime
    effective_to: datetime
    reason: str = Field(min_length=1,max_length=1000)

def local_datetime(value):
    if value.tzinfo is not None:
        return value.astimezone(ZoneInfo('Asia/Bangkok')).replace(tzinfo=None)
    return value

def direct_period(payload, before=None):
    now = now_bangkok()
    start = local_datetime(payload.effective_from)
    end = local_datetime(payload.effective_to)
    if before is not None and before['effective_status']=='ACTIVE':
        original = datetime.fromisoformat(before['effective_from'])
        if start != original:
            raise HTTPException(422,'Active effective start cannot change')
    else:
        if start < now.replace(second=0,microsecond=0):
            raise HTTPException(422,'Effective start cannot be in the past')
        if start < now: start = now
    if end <= max(start,now) or not payload.reason.strip():
        raise HTTPException(422,'Valid effective period and reason required')
    return start,end

def ensure_no_overlap(db,employee,start,end,exclude=None):
    t=table(db,'at_unassigned_location')
    stmt=select(t.c.unassigned_location_code).where(
        t.c.employee_code==employee,t.c.is_active==1,
        t.c.effective_from<=end,t.c.effective_to>=start)
    if exclude is not None: stmt=stmt.where(t.c.unassigned_location_code!=exclude)
    if db.execute(stmt.limit(1)).first():
        raise HTTPException(409,'Overlapping outside authorization already exists')

def direct_assignments(db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    allowed=allowed_employee_codes; direct_schema(db)
    return [r for r in read(db,'at_location_assignment') if allowed is None or r['employee_code'] in allowed]

def direct_save(employee_code:str,payload:DirectLocations,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    check_members(db,actor,[employee_code],allowed_employee_codes=allowed_employee_codes); direct_schema(db); writer_lock(db)
    validate_employees(db,[employee_code])
    codes=set(payload.location_codes); validate_locations(db,sorted(codes))
    before=read(db,'at_location_assignment',filters=dict(employee_code=employee_code))
    existing={r['location_code']:r for r in before}
    for code in sorted(codes | set(existing)):
        enabled=int(code in codes)
        if code in existing:
            if existing[code]['is_active']!=enabled:
                put(db,'at_location_assignment',dict(is_active=enabled,updated_by=actor.employee_code,updated_at=now_bangkok()),dict(assignment_code=existing[code]['assignment_code']))
        elif enabled:
            put(db,'at_location_assignment',dict(assignment_code=allocate(db,'LA'),employee_code=employee_code,location_code=code,is_active=1,created_by=actor.employee_code,created_at=now_bangkok()))
    after=read(db,'at_location_assignment',filters=dict(employee_code=employee_code))
    if before!=after: direct_log(db,actor,employee_code,'SET_LOCATIONS',before,after)
    db.commit(); return after

def outside_rows(db):
    return [dict(r,effective_status=authorization_status(dict(r,effective_from=datetime.fromisoformat(r['effective_from']),effective_to=datetime.fromisoformat(r['effective_to'])))) for r in read(db,'at_unassigned_location')]

def direct_outside_list(db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    allowed=allowed_employee_codes; direct_schema(db)
    return [r for r in outside_rows(db) if allowed is None or r['employee_code'] in allowed]

def direct_outside_create(employee_code:str,payload:OutsideGrant,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    check_members(db,actor,[employee_code],allowed_employee_codes=allowed_employee_codes); direct_schema(db); writer_lock(db)
    validate_employees(db,[employee_code]); start,end=direct_period(payload)
    ensure_no_overlap(db,employee_code,start,end)
    code=allocate(db,'UL')
    put(db,'at_unassigned_location',dict(unassigned_location_code=code,employee_code=employee_code,effective_from=start,effective_to=end,reason=payload.reason.strip(),is_active=1,created_by=actor.employee_code,created_at=now_bangkok()))
    after=next(r for r in outside_rows(db) if r['unassigned_location_code']==code)
    direct_log(db,actor,employee_code,'CREATE_OUTSIDE',None,after); db.commit(); return after

def outside_editable(db,actor,code,*,allowed_employee_codes=frozenset()):
    direct_schema(db); writer_lock(db)
    row=next((r for r in outside_rows(db) if r['unassigned_location_code']==code),None)
    if row is None: raise HTTPException(404,'Authorization not found')
    check_members(db,actor,[row['employee_code']],allowed_employee_codes=allowed_employee_codes)
    if row['effective_status'] not in ('ACTIVE','UPCOMING'): raise HTTPException(409,'Authorization is read only')
    return row

def direct_outside_update(code:str,payload:OutsideGrant,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    before=outside_editable(db,actor,code,allowed_employee_codes=allowed_employee_codes)
    start,end=direct_period(payload,before)
    ensure_no_overlap(db,before['employee_code'],start,end,code)
    put(db,'at_unassigned_location',dict(effective_from=start,effective_to=end,reason=payload.reason.strip(),updated_by=actor.employee_code,updated_at=now_bangkok()),dict(unassigned_location_code=code))
    after=next(r for r in outside_rows(db) if r['unassigned_location_code']==code)
    direct_log(db,actor,before['employee_code'],'UPDATE_OUTSIDE',before,after); db.commit(); return after

def direct_outside_cancel(code:str,db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    before=outside_editable(db,actor,code,allowed_employee_codes=allowed_employee_codes)
    put(db,'at_unassigned_location',dict(is_active=0,updated_by=actor.employee_code,updated_at=now_bangkok()),dict(unassigned_location_code=code))
    after=next(r for r in outside_rows(db) if r['unassigned_location_code']==code)
    direct_log(db,actor,before['employee_code'],'CANCEL_OUTSIDE',before,after); db.commit(); return after

def direct_status(db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):

    return {"ready": 'at_unassigned_location' in inspect(db.connection()).get_table_names() and 'employee_code' in table(db,'at_location_assignment').c}

def direct_history(employee_code:str, before_id:int|None=None, entity_type:str|None=None, entity_code:str|None=None, db:Session=Depends(get_db),actor:Employees=None, allowed_employee_codes: set[str] | None = frozenset()):
    check_members(db,actor,[employee_code],allowed_employee_codes=allowed_employee_codes); direct_schema(db)
    t=table(db,'at_location_assignment_log')
    stmt=select(t).where(t.c.employee_code==employee_code)
    if before_id is not None: stmt=stmt.where(t.c.log_code<before_id)
    if entity_type is not None:
        if entity_type not in ('REGULAR','UNASSIGNED'): raise HTTPException(422,'Invalid history type')
        stmt=stmt.where(t.c.entity_type==entity_type)
    if entity_code is not None: stmt=stmt.where(t.c.entity_code==entity_code)
    result=[]
    for row in db.execute(stmt.order_by(t.c.log_code.desc()).limit(101)).mappings():
        item=dict(row)
        for source,target in (('before_data','before'),('after_data','after')):
            value=item.pop(source)
            item[target]=json.loads(value) if value else None
        result.append(item)
    return {"items":result[:100],"next_before_id":result[99]["log_code"] if len(result)>100 else None}


# Explicit guarded routes; shared handlers are not exposed directly.
@router.get('/hr/locations/hr/user-location-assignments/groups')
@hr_required(parameter="actor")
def hr_groups(db:Session=Depends(get_db),actor:Employees=None):
    return groups(db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/groups')
@team_required(parameter="actor")
def team_groups(db:Session=Depends(get_db),actor:Employees=None):
    return groups(db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/groups')
@admin_required(parameter="actor")
def admin_groups(db:Session=Depends(get_db),actor:Employees=None):
    return groups(db=db, actor=actor, allowed_employee_codes=None)

@router.get('/hr/locations/hr/user-location-assignments/employees')
@hr_required(parameter="actor")
def hr_employees(db:Session=Depends(get_db),actor:Employees=None):
    return employees(db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/employees')
@team_required(parameter="actor")
def team_employees(db:Session=Depends(get_db),actor:Employees=None):
    return employees(db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/employees')
@admin_required(parameter="actor")
def admin_employees(db:Session=Depends(get_db),actor:Employees=None):
    return employees(db=db, actor=actor, allowed_employee_codes=None)

@router.post('/hr/locations/hr/user-location-assignments/groups')
@dedicated_history
@hr_required(parameter="actor")
def hr_create_group(payload:Group,db:Session=Depends(get_db),actor:Employees=None):
    return create_group(payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/team/locations/hr/user-location-assignments/groups')
@dedicated_history
@team_required(parameter="actor")
def team_create_group(payload:Group,db:Session=Depends(get_db),actor:Employees=None):
    return create_group(payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.post('/admin/locations/hr/user-location-assignments/groups')
@dedicated_history
@admin_required(parameter="actor")
def admin_create_group(payload:Group,db:Session=Depends(get_db),actor:Employees=None):
    return create_group(payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/hr/locations/hr/user-location-assignments/groups/{code}')
@dedicated_history
@hr_required(parameter="actor")
def hr_update_group(code:str,payload:Group,db:Session=Depends(get_db),actor:Employees=None):
    return update_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/team/locations/hr/user-location-assignments/groups/{code}')
@dedicated_history
@team_required(parameter="actor")
def team_update_group(code:str,payload:Group,db:Session=Depends(get_db),actor:Employees=None):
    return update_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.put('/admin/locations/hr/user-location-assignments/groups/{code}')
@dedicated_history
@admin_required(parameter="actor")
def admin_update_group(code:str,payload:Group,db:Session=Depends(get_db),actor:Employees=None):
    return update_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/hr/locations/hr/user-location-assignments/assignments')
@hr_required(parameter="actor")
def hr_assignments(db:Session=Depends(get_db),actor:Employees=None):
    return assignments(db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/assignments')
@team_required(parameter="actor")
def team_assignments(db:Session=Depends(get_db),actor:Employees=None):
    return assignments(db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/assignments')
@admin_required(parameter="actor")
def admin_assignments(db:Session=Depends(get_db),actor:Employees=None):
    return assignments(db=db, actor=actor, allowed_employee_codes=None)

@router.post('/hr/locations/hr/user-location-assignments/assignments')
@dedicated_history
@hr_required(parameter="actor")
def hr_create_assignment(payload:Assignment,db:Session=Depends(get_db),actor:Employees=None):
    return create_assignment(payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/team/locations/hr/user-location-assignments/assignments')
@dedicated_history
@team_required(parameter="actor")
def team_create_assignment(payload:Assignment,db:Session=Depends(get_db),actor:Employees=None):
    return create_assignment(payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.post('/admin/locations/hr/user-location-assignments/assignments')
@dedicated_history
@admin_required(parameter="actor")
def admin_create_assignment(payload:Assignment,db:Session=Depends(get_db),actor:Employees=None):
    return create_assignment(payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/hr/locations/hr/user-location-assignments/assignments/{code}/cancel')
@dedicated_history
@hr_required(parameter="actor")
def hr_cancel_assignment(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return cancel_assignment(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/team/locations/hr/user-location-assignments/assignments/{code}/cancel')
@dedicated_history
@team_required(parameter="actor")
def team_cancel_assignment(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return cancel_assignment(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.post('/admin/locations/hr/user-location-assignments/assignments/{code}/cancel')
@dedicated_history
@admin_required(parameter="actor")
def admin_cancel_assignment(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return cancel_assignment(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/hr/locations/hr/user-location-assignments/history/{code}')
@hr_required(parameter="actor")
def hr_history(code:str,db:Session=Depends(get_db),actor:Employees=None):
    return history(code=code, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/history/{code}')
@team_required(parameter="actor")
def team_history(code:str,db:Session=Depends(get_db),actor:Employees=None):
    return history(code=code, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/history/{code}')
@admin_required(parameter="actor")
def admin_history(code:str,db:Session=Depends(get_db),actor:Employees=None):
    return history(code=code, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/hr/locations/hr/user-location-assignments/permissions/{employee_code}')
@hr_required(parameter="actor")
def hr_permissions(employee_code:str,day:date,db:Session=Depends(get_db),actor:Employees=None):
    return permissions(employee_code=employee_code, day=day, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/permissions/{employee_code}')
@team_required(parameter="actor")
def team_permissions(employee_code:str,day:date,db:Session=Depends(get_db),actor:Employees=None):
    return permissions(employee_code=employee_code, day=day, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/permissions/{employee_code}')
@admin_required(parameter="actor")
def admin_permissions(employee_code:str,day:date,db:Session=Depends(get_db),actor:Employees=None):
    return permissions(employee_code=employee_code, day=day, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/hr/locations/hr/user-location-assignments/groups/{code}/delete')
@dedicated_history
@hr_required(parameter="actor")
def hr_delete_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return delete_user_location_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/team/locations/hr/user-location-assignments/groups/{code}/delete')
@dedicated_history
@team_required(parameter="actor")
def team_delete_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return delete_user_location_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.post('/admin/locations/hr/user-location-assignments/groups/{code}/delete')
@dedicated_history
@admin_required(parameter="actor")
def admin_delete_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return delete_user_location_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/hr/locations/hr/user-location-assignments/groups/{code}/deactivate')
@dedicated_history
@hr_required(parameter="actor")
def hr_deactivate_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return deactivate_user_location_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/team/locations/hr/user-location-assignments/groups/{code}/deactivate')
@dedicated_history
@team_required(parameter="actor")
def team_deactivate_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return deactivate_user_location_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.post('/admin/locations/hr/user-location-assignments/groups/{code}/deactivate')
@dedicated_history
@admin_required(parameter="actor")
def admin_deactivate_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    return deactivate_user_location_group(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/hr/locations/hr/user-location-assignments/assignments/{code}')
@dedicated_history
@hr_required(parameter="actor")
def hr_update_user_location_assignment(code:str,payload:Assignment,db:Session=Depends(get_db),actor:Employees=None):
    return update_user_location_assignment(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/team/locations/hr/user-location-assignments/assignments/{code}')
@dedicated_history
@team_required(parameter="actor")
def team_update_user_location_assignment(code:str,payload:Assignment,db:Session=Depends(get_db),actor:Employees=None):
    return update_user_location_assignment(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.put('/admin/locations/hr/user-location-assignments/assignments/{code}')
@dedicated_history
@admin_required(parameter="actor")
def admin_update_user_location_assignment(code:str,payload:Assignment,db:Session=Depends(get_db),actor:Employees=None):
    return update_user_location_assignment(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/hr/locations/hr/user-location-assignments/groups/{group_code}/individual-rules')
@dedicated_history
@hr_required(parameter="actor")
def hr_save_individual_rules(group_code:str,payload:IndividualRules,db:Session=Depends(get_db),actor:Employees=None):
    return save_individual_rules(group_code=group_code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/team/locations/hr/user-location-assignments/groups/{group_code}/individual-rules')
@dedicated_history
@team_required(parameter="actor")
def team_save_individual_rules(group_code:str,payload:IndividualRules,db:Session=Depends(get_db),actor:Employees=None):
    return save_individual_rules(group_code=group_code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.put('/admin/locations/hr/user-location-assignments/groups/{group_code}/individual-rules')
@dedicated_history
@admin_required(parameter="actor")
def admin_save_individual_rules(group_code:str,payload:IndividualRules,db:Session=Depends(get_db),actor:Employees=None):
    return save_individual_rules(group_code=group_code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/hr/locations/hr/user-location-assignments/groups-with-rules')
@dedicated_history
@hr_required(parameter="actor")
def hr_create_group_with_rules(payload:CreateGroupWithRules,db:Session=Depends(get_db),actor:Employees=None):
    return create_group_with_rules(payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/team/locations/hr/user-location-assignments/groups-with-rules')
@dedicated_history
@team_required(parameter="actor")
def team_create_group_with_rules(payload:CreateGroupWithRules,db:Session=Depends(get_db),actor:Employees=None):
    return create_group_with_rules(payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.post('/admin/locations/hr/user-location-assignments/groups-with-rules')
@dedicated_history
@admin_required(parameter="actor")
def admin_create_group_with_rules(payload:CreateGroupWithRules,db:Session=Depends(get_db),actor:Employees=None):
    return create_group_with_rules(payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/hr/locations/hr/user-location-assignments/direct/assignments')
@hr_required(parameter="actor")
def hr_direct_assignments(db:Session=Depends(get_db),actor:Employees=None):
    return direct_assignments(db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/direct/assignments')
@team_required(parameter="actor")
def team_direct_assignments(db:Session=Depends(get_db),actor:Employees=None):
    return direct_assignments(db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/direct/assignments')
@admin_required(parameter="actor")
def admin_direct_assignments(db:Session=Depends(get_db),actor:Employees=None):
    return direct_assignments(db=db, actor=actor, allowed_employee_codes=None)

@router.put('/hr/locations/hr/user-location-assignments/direct/assignments/{employee_code}')
@dedicated_history
@hr_required(parameter="actor")
def hr_direct_save(employee_code:str,payload:DirectLocations,db:Session=Depends(get_db),actor:Employees=None):
    return direct_save(employee_code=employee_code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/team/locations/hr/user-location-assignments/direct/assignments/{employee_code}')
@dedicated_history
@team_required(parameter="actor")
def team_direct_save(employee_code:str,payload:DirectLocations,db:Session=Depends(get_db),actor:Employees=None):
    return direct_save(employee_code=employee_code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.put('/admin/locations/hr/user-location-assignments/direct/assignments/{employee_code}')
@dedicated_history
@admin_required(parameter="actor")
def admin_direct_save(employee_code:str,payload:DirectLocations,db:Session=Depends(get_db),actor:Employees=None):
    return direct_save(employee_code=employee_code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/hr/locations/hr/user-location-assignments/direct/unassigned')
@hr_required(parameter="actor")
def hr_direct_outside_list(db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_list(db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/direct/unassigned')
@team_required(parameter="actor")
def team_direct_outside_list(db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_list(db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/direct/unassigned')
@admin_required(parameter="actor")
def admin_direct_outside_list(db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_list(db=db, actor=actor, allowed_employee_codes=None)

@router.post('/hr/locations/hr/user-location-assignments/direct/unassigned/{employee_code}')
@dedicated_history
@hr_required(parameter="actor")
def hr_direct_outside_create(employee_code:str,payload:OutsideGrant,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_create(employee_code=employee_code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/team/locations/hr/user-location-assignments/direct/unassigned/{employee_code}')
@dedicated_history
@team_required(parameter="actor")
def team_direct_outside_create(employee_code:str,payload:OutsideGrant,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_create(employee_code=employee_code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.post('/admin/locations/hr/user-location-assignments/direct/unassigned/{employee_code}')
@dedicated_history
@admin_required(parameter="actor")
def admin_direct_outside_create(employee_code:str,payload:OutsideGrant,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_create(employee_code=employee_code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/hr/locations/hr/user-location-assignments/direct/unassigned/{code}')
@dedicated_history
@hr_required(parameter="actor")
def hr_direct_outside_update(code:str,payload:OutsideGrant,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_update(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.put('/team/locations/hr/user-location-assignments/direct/unassigned/{code}')
@dedicated_history
@team_required(parameter="actor")
def team_direct_outside_update(code:str,payload:OutsideGrant,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_update(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.put('/admin/locations/hr/user-location-assignments/direct/unassigned/{code}')
@dedicated_history
@admin_required(parameter="actor")
def admin_direct_outside_update(code:str,payload:OutsideGrant,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_update(code=code, payload=payload, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/hr/locations/hr/user-location-assignments/direct/unassigned/{code}/cancel')
@dedicated_history
@hr_required(parameter="actor")
def hr_direct_outside_cancel(code:str,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_cancel(code=code, db=db, actor=actor, allowed_employee_codes=None)

@router.post('/team/locations/hr/user-location-assignments/direct/unassigned/{code}/cancel')
@dedicated_history
@team_required(parameter="actor")
def team_direct_outside_cancel(code:str,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_cancel(code=code, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.post('/admin/locations/hr/user-location-assignments/direct/unassigned/{code}/cancel')
@dedicated_history
@admin_required(parameter="actor")
def admin_direct_outside_cancel(code:str,db:Session=Depends(get_db),actor:Employees=None):
    return direct_outside_cancel(code=code, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/hr/locations/hr/user-location-assignments/direct/status')
@hr_required(parameter="actor")
def hr_direct_status(db:Session=Depends(get_db),actor:Employees=None):
    return direct_status(db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/direct/status')
@team_required(parameter="actor")
def team_direct_status(db:Session=Depends(get_db),actor:Employees=None):
    return direct_status(db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/direct/status')
@admin_required(parameter="actor")
def admin_direct_status(db:Session=Depends(get_db),actor:Employees=None):
    return direct_status(db=db, actor=actor, allowed_employee_codes=None)

@router.get('/hr/locations/hr/user-location-assignments/direct/history/{employee_code}')
@hr_required(parameter="actor")
def hr_direct_history(employee_code:str, before_id:int|None=None, entity_type:str|None=None, entity_code:str|None=None, db:Session=Depends(get_db),actor:Employees=None):
    return direct_history(employee_code=employee_code, before_id=before_id, entity_type=entity_type, entity_code=entity_code, db=db, actor=actor, allowed_employee_codes=None)

@router.get('/team/locations/hr/user-location-assignments/direct/history/{employee_code}')
@team_required(parameter="actor")
def team_direct_history(employee_code:str, before_id:int|None=None, entity_type:str|None=None, entity_code:str|None=None, db:Session=Depends(get_db),actor:Employees=None):
    return direct_history(employee_code=employee_code, before_id=before_id, entity_type=entity_type, entity_code=entity_code, db=db, actor=actor, allowed_employee_codes=set(team_employee_codes(db, actor)))

@router.get('/admin/locations/hr/user-location-assignments/direct/history/{employee_code}')
@admin_required(parameter="actor")
def admin_direct_history(employee_code:str, before_id:int|None=None, entity_type:str|None=None, entity_code:str|None=None, db:Session=Depends(get_db),actor:Employees=None):
    return direct_history(employee_code=employee_code, before_id=before_id, entity_type=entity_type, entity_code=entity_code, db=db, actor=actor, allowed_employee_codes=None)
