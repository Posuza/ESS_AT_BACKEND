# ESS_REDUCED_LOCATION_V1
from datetime import date, datetime
from zoneinfo import ZoneInfo
import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.core import get_db
from app.core.code_sequences import next_number, mysql_writer_lock
from app.models.employees import Employees
from app.models.roles import Role

router = APIRouter(prefix="/hr/user-location-assignments", tags=["user location assignments"])
def run(db,sql,**p):
    from app.services.attendance_group_gate import group_sql
    sql = group_sql(db, sql)
    if db.get_bind().dialect.name == "mysql":
        sql = sql.replace("ON CONFLICT(group_code,employee_code) DO UPDATE SET", "ON DUPLICATE KEY UPDATE")
        import re
        sql = re.sub(r"excluded\.([a-z_]+)", r"VALUES(\1)", sql)
    return db.execute(text(sql),p)
def rows(db,sql,**p):
    result = [dict(r) for r in run(db,sql,**p).mappings()]
    for row in result:
        for key, value in row.items():
            if isinstance(value, (date, datetime)):
                row[key] = value.isoformat()
    return result
# ESS_LOCATION_ORG_SCOPE_V3
from app.api.dependencies.authorization.management_scope import resolve_management_scope

def allowed_team(db, actor):
    if not actor or not actor.is_active:
        raise HTTPException(403, 'Management permission required')
    scope=resolve_management_scope(db, actor, team_only=False)
    if scope is None:
        raise HTTPException(403, 'Management permission required')
    if scope.kind=='ALL': return None
    # Location-only exception: organizational scope, including self and peers/seniors.
    # Include inactive employees for historical authorization; creation still validates active members.
    keys={'FIELD':('field_id',),'DEPARTMENT':('field_id','department_id'),'DIVISION':('field_id','department_id','division_id')}.get(scope.kind)
    if not keys: raise HTTPException(403,'Unsupported management scope')
    params={k:getattr(scope,k,None) for k in keys}
    if any(not isinstance(v,int) or v<=0 for v in params.values()):
        raise HTTPException(403,'Incomplete management scope')
    return {r['employee_code'] for r in rows(db,'SELECT employee_code FROM employees WHERE '+' AND '.join(k+'=:'+k for k in keys),**params)}

def require_hr(db,actor):
    allowed_team(db,actor)

def check_members(db,actor,codes):
    allowed=allowed_team(db,actor)
    if allowed is not None and (not codes or not set(codes)<=allowed):
        raise HTTPException(403,'Employee outside your organizational scope')

def group_members_for_scope(db,code):
    records=rows(db,'SELECT employee_code,is_deleted FROM at_user_group WHERE group_code=:c',c=code)
    current={r['employee_code'] for r in records if not r['is_deleted']}
    return current or {r['employee_code'] for r in records}

def assignment_members_for_scope(db,code):
    members=set()
    for r in rows(db,'SELECT employee_snapshot FROM at_location_assignment WHERE assignment_code=:c',c=code):
        try:
            values=json.loads(r['employee_snapshot'])
            if not isinstance(values,list) or any(not isinstance(v,str) for v in values): raise ValueError()
            members.update(values)
        except (ValueError,TypeError):
            raise HTTPException(403,'Invalid assignment membership snapshot')
    return members

def group_visible(db,actor,code):
    allowed=allowed_team(db,actor)
    if allowed is None: return True
    members=group_members_for_scope(db,code)
    return bool(members) and members<=allowed

def group_readable(db,actor,code):
    return group_visible(db,actor,code)

def check_group(db,actor,code):
    if not group_visible(db,actor,code): raise HTTPException(403,'Group outside your organizational scope')

def assignment_visible(db,actor,a):
    allowed=allowed_team(db,actor)
    if allowed is None: return True
    members=assignment_members_for_scope(db,a['assignment_code'])
    return bool(members) and members<=allowed and group_visible(db,actor,a['group_code'])

def check_assignment(db,actor,code):
    a=assignment(db,code)
    if not assignment_visible(db,actor,a): raise HTTPException(403,'Assignment outside your organizational scope')
    return a

def check_history_scope(db,actor,code):
    allowed=allowed_team(db,actor)
    if allowed is None: return
    if code.startswith('UG'):
        check_group(db,actor,code)
        members={r['employee_code'] for r in rows(db,'SELECT employee_code FROM at_user_group WHERE group_code=:c',c=code)}
        for r in rows(db,'SELECT DISTINCT assignment_code FROM at_location_assignment WHERE group_code=:c',c=code):
            members.update(assignment_members_for_scope(db,r['assignment_code']))
    elif code.startswith('LA'):
        check_assignment(db,actor,code)
        members=assignment_members_for_scope(db,code)
    else: raise HTTPException(403,'History outside your organizational scope')
    # Historical membership edits may contain people no longer in scope.
    for r in rows(db,'SELECT before_data,after_data FROM at_location_assignment_log WHERE entity_code=:c',c=code):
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
    if db.get_bind().dialect.name == 'mysql':
        return f'{p}{next_number(db,p):03d}'
    run(db,"UPDATE at_schedule_code_sequence SET last_no=last_no+1 WHERE sequence_key=:p",p=p)
    return f"{p}{run(db,'SELECT last_no FROM at_schedule_code_sequence WHERE sequence_key=:p',p=p).scalar_one():03d}"
def reason(s):
    if not s.strip(): raise HTTPException(422,"Reason required")
    return s.strip()
def audit(db,actor,code,action,before,after,why):
    run(db,"INSERT INTO at_location_assignment_log(log_code,entity_code,action,before_data,after_data,reason,changed_by) VALUES (:id,:c,:a,:b,:n,:r,:u)",id=allocate(db,"LL"),c=code,a=action,b=json.dumps(before,ensure_ascii=False,default=str) if before is not None else None,n=json.dumps(after,ensure_ascii=False,default=str) if after is not None else None,r=reason(why),u=actor.employee_code)
class Group(BaseModel):
    name:str=Field(min_length=1,max_length=150)
    employee_codes:list[str]=Field(min_length=1,max_length=1000)
    reason:str=Field(min_length=1,max_length=1000)
class Assignment(BaseModel):
    permission_status:str=Field(default="NORMAL",pattern="^(NORMAL|ABNORMAL)$")
    group_code:str
    start_date:date
    end_date:date
    location_codes:list[str]=Field(min_length=1,max_length=500)
    reason:str=Field(min_length=1,max_length=1000)
class Cancel(BaseModel):
    reason:str=Field(min_length=1,max_length=1000)
def group(db,c):
    r=rows(db,"SELECT * FROM at_user_group WHERE group_code=:c ORDER BY employee_code",c=c)
    if not r: raise HTTPException(404,"Group not found")
    return dict(r[0],name=r[0]['group_name'],is_active=int(any(x['is_active'] and not x['is_deleted'] for x in r)),employee_codes=[x['employee_code'] for x in r if x['is_active'] and not x['is_deleted']])
def assignment(db,c):
    r=rows(db,"SELECT * FROM at_location_assignment WHERE assignment_code=:c ORDER BY location_code",c=c)
    if not r: raise HTTPException(404,"Assignment not found")
    return dict(r[0],permission_status=r[0]['status'],is_cancelled=r[0]['is_deleted'],location_codes=[x['location_code'] for x in r],employee_codes=json.loads(r[0]['employee_snapshot']))
def validate_employees(db,codes):
    for c in codes:
        if not run(db,"SELECT 1 FROM employees WHERE employee_code=:c AND is_active=1",c=c).first(): raise HTTPException(422,"Invalid or inactive employee: "+c)
def validate_locations(db,codes):
    for code in codes:
        if not run(db,"SELECT 1 FROM at_site_location WHERE location_code=:code AND is_active=1",code=code).first(): raise HTTPException(422,"Invalid or inactive location: "+code)
@router.get('/groups')
@authen.employee
def groups(db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor)
    return [group(db,r['group_code']) for r in rows(db,"SELECT DISTINCT group_code FROM at_user_group ORDER BY group_code") if group_visible(db,actor,r['group_code'])]
@router.get('/employees')
@authen.employee
def employees(db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor)
    allowed=allowed_team(db,actor)
    return [r for r in rows(db,"SELECT employee_code,first_name,last_name FROM employees WHERE is_active=1 ORDER BY employee_code") if allowed is None or r["employee_code"] in allowed]
@router.post('/groups')
@authen.employee
def create_group(payload:Group,db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor); reason(payload.reason)
    codes=sorted(set(payload.employee_codes)); check_members(db,actor,codes); validate_employees(db,codes); c=allocate(db,'UG')
    if not payload.name.strip(): raise HTTPException(422,"Name required")
    for e in codes: run(db,"INSERT INTO at_user_group(group_code,group_name,employee_code,created_by) VALUES (:c,:n,:e,:u)",c=c,n=payload.name.strip(),e=e,u=actor.employee_code)
    result=group(db,c); audit(db,actor,c,'CREATE_GROUP',None,result,payload.reason); db.commit(); return result
@router.put('/groups/{code}')
@authen.employee
def update_group(code:str,payload:Group,db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor); reason(payload.reason)
    # Acquire SQLite writer lock before reading the before-image.
    if db.get_bind().dialect.name == 'mysql': mysql_writer_lock(db)
    else: run(db,"UPDATE at_schedule_code_sequence SET last_no=last_no WHERE sequence_key='UG'")
    check_group(db,actor,code); check_members(db,actor,[r["employee_code"] for r in rows(db,"SELECT employee_code FROM at_user_group WHERE group_code=:c",c=code)]); before=group(db,code); codes=sorted(set(payload.employee_codes)); check_members(db,actor,codes); validate_employees(db,codes)
    if not payload.name.strip(): raise HTTPException(422,"Name required")
    if not before['is_active']: raise HTTPException(409,'Inactive group')
    run(db,"UPDATE at_user_group SET group_name=:n,is_deleted=1,is_active=0,updated_by=:u,updated_at=CURRENT_TIMESTAMP WHERE group_code=:c",n=payload.name.strip(),u=actor.employee_code,c=code)
    for e in codes: run(db,"INSERT INTO at_user_group(group_code,group_name,employee_code,created_by) VALUES (:c,:n,:e,:u) ON CONFLICT(group_code,employee_code) DO UPDATE SET is_deleted=0,is_active=1,updated_by=:u,updated_at=CURRENT_TIMESTAMP",c=code,n=payload.name.strip(),e=e,u=actor.employee_code)
    after=group(db,code); audit(db,actor,code,'UPDATE_GROUP',before,after,payload.reason); db.commit(); return after
@router.get('/assignments')
@authen.employee
def assignments(db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor); today=datetime.now(ZoneInfo('Asia/Bangkok')).date().isoformat()
    result=[]
    for r in rows(db,"SELECT DISTINCT assignment_code,start_date FROM at_location_assignment ORDER BY start_date DESC,assignment_code"):
        a=assignment(db,r['assignment_code']);
        if not assignment_visible(db,actor,a): continue
        a['status']='CANCELLED' if a['is_cancelled'] else 'UPCOMING' if today<a['start_date'] else 'EXPIRED' if today>a['end_date'] else 'ACTIVE'; result.append(a)
    return result
@router.post('/assignments')
@authen.employee
def create_assignment(payload:Assignment,db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor); reason(payload.reason)
    if payload.end_date<payload.start_date: raise HTTPException(422,"Invalid date range")
    c=allocate(db,'LA'); check_group(db,actor,payload.group_code); g=group(db,payload.group_code); codes=sorted(set(payload.location_codes)); validate_locations(db,codes); validate_employees(db,g['employee_codes'])
    if not g['is_active'] or not g['employee_codes']: raise HTTPException(422,"Inactive or empty group")
    for code in codes: run(db,"INSERT INTO at_location_assignment(assignment_code,group_code,location_code,start_date,end_date,status,created_by,employee_snapshot) VALUES (:c,:g,:l,:s,:e,:st,:u,:m)",c=c,g=payload.group_code,l=code,s=str(payload.start_date),e=str(payload.end_date),st=payload.permission_status,u=actor.employee_code,m=json.dumps(g['employee_codes']))
    result=assignment(db,c); audit(db,actor,c,'CREATE_ASSIGNMENT',None,result,payload.reason); db.commit(); return result
@router.post('/assignments/{code}/cancel')
@authen.employee
def cancel_assignment(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor); reason(payload.reason)
    if db.get_bind().dialect.name == 'mysql': mysql_writer_lock(db)
    else: run(db,"UPDATE at_schedule_code_sequence SET last_no=last_no WHERE sequence_key='LA'")
    before=check_assignment(db,actor,code)
    if before['is_cancelled']: raise HTTPException(409,"Already cancelled")
    run(db,"UPDATE at_location_assignment SET is_active=0,is_deleted=1,updated_by=:u,updated_at=CURRENT_TIMESTAMP WHERE assignment_code=:c",c=code,u=actor.employee_code)
    after=assignment(db,code); audit(db,actor,code,'CANCEL_ASSIGNMENT',before,after,payload.reason); db.commit(); return after
@router.get('/history/{code}')
@authen.employee
def history(code:str,db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor)
    check_history_scope(db,actor,code)
    return rows(db,"SELECT * FROM at_location_assignment_log WHERE entity_code=:c ORDER BY changed_at DESC,log_code DESC",c=code)
@router.get('/permissions/{employee_code}')
@authen.employee
def permissions(employee_code:str,day:date,db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor); check_members(db,actor,[employee_code]); validate_employees(db,[employee_code])
    from app.services.attendance_group_gate import QUERY
    candidates=run(db,QUERY,employee=employee_code,day=str(day)).all()
    ids={site for _,site,st in candidates if st=='NORMAL'}-{site for _,site,st in candidates if st=='ABNORMAL'}
    return [dict(r,allowed=r['location_id'] in ids) for r in rows(db,"SELECT location_id,location_code,location_name FROM at_site_location WHERE is_active=1 ORDER BY location_name")]

@router.post('/groups/{code}/deactivate')
@authen.employee
def deactivate_user_location_group(code:str,payload:Cancel,db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor); reason(payload.reason)
    if db.get_bind().dialect.name == 'mysql': mysql_writer_lock(db)
    else: run(db,"UPDATE at_schedule_code_sequence SET last_no=last_no WHERE sequence_key='UG'")
    check_group(db,actor,code); check_members(db,actor,[r["employee_code"] for r in rows(db,"SELECT employee_code FROM at_user_group WHERE group_code=:c",c=code)]); before=group(db,code)
    if not before['is_active']: raise HTTPException(409,'Already inactive')
    run(db,"UPDATE at_user_group SET is_active=0,updated_by=:u,updated_at=CURRENT_TIMESTAMP WHERE group_code=:c",c=code,u=actor.employee_code)
    after=group(db,code); audit(db,actor,code,'DEACTIVATE_GROUP',before,after,payload.reason); db.commit(); return after

@router.put('/assignments/{code}')
@authen.employee
def update_user_location_assignment(code:str,payload:Assignment,db:Session=Depends(get_db),actor:Employees=None):
    require_hr(db,actor); reason(payload.reason)
    today=datetime.now(ZoneInfo('Asia/Bangkok')).date()
    # ESS_ACTIVE_ASSIGNMENT_EDIT_V1
    if payload.end_date<payload.start_date or payload.end_date<today: raise HTTPException(422,'Invalid or expired date range')
    if db.get_bind().dialect.name == 'mysql': mysql_writer_lock(db)
    else: run(db,"UPDATE at_schedule_code_sequence SET last_no=last_no WHERE sequence_key='LA'")
    before=check_assignment(db,actor,code)
    if before['is_cancelled'] or before['end_date']<str(today): raise HTTPException(409,'Cancelled or expired assignments cannot be edited')
    if before['start_date']<=str(today):
        if str(payload.start_date)!=before['start_date']: raise HTTPException(422,'An active assignment start date cannot be changed')
    elif payload.start_date<today: raise HTTPException(422,'Start date cannot be in the past')
    if payload.group_code!=before['group_code']: raise HTTPException(422,'Group cannot be changed; create a new assignment')
    codes=sorted(set(payload.location_codes)); validate_locations(db,codes)
    run(db,"DELETE FROM at_location_assignment WHERE assignment_code=:c",c=code)
    for location_code in codes: run(db,"INSERT INTO at_location_assignment(assignment_code,group_code,location_code,start_date,end_date,status,created_by,created_at,updated_by,updated_at,employee_snapshot) VALUES (:c,:g,:l,:s,:e,:st,:cb,:ca,:u,CURRENT_TIMESTAMP,:m)",c=code,g=before['group_code'],l=location_code,s=str(payload.start_date),e=str(payload.end_date),st=payload.permission_status,cb=before['created_by'],ca=before['created_at'],u=actor.employee_code,m=json.dumps(before['employee_codes']))
    after=assignment(db,code); audit(db,actor,code,'UPDATE_ASSIGNMENT',before,after,payload.reason); db.commit(); return after
