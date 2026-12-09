"""Reusable schedule designs and calendar generation."""
from datetime import date, datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, delete, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api.dependencies import authen
from app.core import get_db
from app.api.endpoints.hr_governance import _audit
from app.core.at_auditlog import dedicated_history
from app.models.attendance_schedule import ScheduleDesign, ScheduleDesignItem
from app.models.employees import Employees
from app.models.shift_template import ShiftTemplate as Shift
from app.services.scheduling.design_calendar import resolve_design_rows
from app.services.scheduling.code_lookup import resolve_code
from .common import Mode, days, access
from app.api.dependencies.authorization.template_scope import require_template_user, template_owner_codes, can_manage_template, require_template_owner
from .schemas import DesignInput, GenerateInput
router=APIRouter()

def design_data(db,d):
    rules=list(db.scalars(select(ScheduleDesignItem).where(ScheduleDesignItem.schedule_template_code==d.schedule_template_code).order_by(ScheduleDesignItem.sequence_no)))
    return {'id':d.schedule_template_code,'code':d.schedule_template_code,'schedule_template_code':d.design_code,'name':d.design_name,'version':d.version,'is_active':d.is_active,'created_by':d.created_by,'created_at':d.created_at,'updated_by':d.updated_by,'updated_at':d.updated_at,**d.settings,'items':[{'type':r.rule['day_type'],**r.rule,'shift_code':r.rule.get('shift_template_code') or r.rule.get('shift_code'),'schedule_template_item_code':r.schedule_template_item_code} for r in rules]}


def get_design(db, actor, mode, id, *, write=False):
    d=db.get(ScheduleDesign,resolve_code(db,"schedule_template",id))
    if d is None: raise HTTPException(404,'Design not found')
    if write: require_template_owner(db,actor,d.created_by,mode=mode)
    elif not d.is_active and not can_manage_template(db,actor,d.created_by,mode=mode): raise HTTPException(404,'Design not found')
    return d


@router.get('/{mode}/designs')
@authen.employee
def list_designs(mode:Mode,reusable:bool=False,db:Session=Depends(get_db),actor:Employees = None):
    access(db,actor,mode)
    q=select(ScheduleDesign).order_by(ScheduleDesign.design_code)
    if reusable: q=q.where(ScheduleDesign.is_active == True)
    else:
        owners=template_owner_codes(db,actor,mode=mode)
        if owners is not None: q=q.where((ScheduleDesign.is_active == True) | ScheduleDesign.created_by.in_(owners))
    return [design_data(db,d) for d in db.scalars(q)]


@router.post('/{mode}/designs')
@router.put('/{mode}/designs/{schedule_template_code}')
@dedicated_history
@authen.employee
def save_design(mode:Mode,payload:DesignInput,request:Request,schedule_template_code:str|None=None,db:Session=Depends(get_db),actor:Employees = None):
    access(db,actor,mode)
    d=get_design(db,actor,mode,schedule_template_code,write=True) if schedule_template_code is not None else None
    if d and payload.expected_version!=d.version: raise HTTPException(409,'Design changed; reopen it')
    # Yearly designs also use CUSTOM internally, so distinguish by period type.
    incoming_custom = payload.design_type == 'CUSTOM' and payload.period_type != 'YEAR'
    legacy_custom = d is not None and d.settings.get('design_type') == 'CUSTOM' and d.settings.get('period_type') != 'YEAR'
    if incoming_custom and not legacy_custom:
        raise HTTPException(400, 'รูปแบบกำหนดเองใช้ได้เฉพาะตารางงานพนักงาน')
    before=design_data(db,d) if d else {}
    for i in payload.items:
        if i.shift_code is not None:
            i.shift_code=resolve_code(db,"shift_template",i.shift_code)
            shift=db.get(Shift,i.shift_code)
            if not shift or shift.mark_flag or not shift.is_active: raise HTTPException(400,"Shift missing or inactive")
            if shift.shift_type != i.day_type: raise HTTPException(400, 'Shift template type must match day type')
    name=payload.schedule_name.strip()
    if not name: raise HTTPException(400,'Name required')
    duplicate=select(ScheduleDesign.schedule_template_code).where(func.lower(func.trim(ScheduleDesign.design_name))==name.lower())
    if d is not None: duplicate=duplicate.where(ScheduleDesign.schedule_template_code!=d.schedule_template_code)
    if db.scalar(duplicate.limit(1)) is not None: raise HTTPException(409,'ชื่อนี้มีอยู่แล้ว กรุณาใช้ชื่ออื่น')
    try:
        if d is None:
            d=ScheduleDesign(design_name=name,settings={},created_by=actor.employee_code);db.add(d);db.flush();db.refresh(d)
        else: d.version+=1
        d.design_name=name;d.is_active=payload.is_active
        d.settings=payload.model_dump(mode='json',exclude={'items','schedule_code','schedule_name','is_active','expected_version','reason'})
        d.updated_at=datetime.now();d.updated_by=actor.employee_code
        save_template_items(db,d,payload.items)
        db.flush();after=design_data(db,d);_audit(db,actor,request,'SCHEDULE_TEMPLATE_SAVED',str(d.schedule_template_code),before,after,payload.reason);db.commit();return after
    except IntegrityError as e: db.rollback();raise HTTPException(409,'Duplicate or invalid design') from e


def save_template_items(db, design, items):
    existing=list(db.scalars(select(ScheduleDesignItem).where(ScheduleDesignItem.schedule_template_code==design.schedule_template_code).order_by(ScheduleDesignItem.sequence_no)))
    by_code={row.schedule_template_item_code:row for row in existing}
    used=set(); planned=[]
    for n,item in enumerate(items,1):
        rule={**item.model_dump(mode='json',exclude={'schedule_template_item_code'}),'work_mode':None}
        rule['shift_template_code']=rule.pop('shift_code',None)
        code=item.schedule_template_item_code
        if code:
            row=by_code.get(code)
            if row is None or code in used: raise HTTPException(409,'Invalid or duplicate template item code')
        else:
            row=next((r for r in existing if r.schedule_template_item_code not in used and {**r.rule,"work_mode":None}==rule),None)
        if row is not None: used.add(row.schedule_template_item_code)
        planned.append((n,row,rule))
    # Move retained sequence numbers out of the way before reordering.
    offset=max([r.sequence_no for r in existing]+[len(items)])+len(items)+1
    for row in existing:
        if row.schedule_template_item_code not in used: db.delete(row)
        else: row.sequence_no+=offset
    db.flush()
    for n,row,rule in planned:
        if row is None: db.add(ScheduleDesignItem(schedule_template_code=design.schedule_template_code,sequence_no=n,rule=rule))
        else: row.sequence_no=n;row.rule=rule
    db.flush()
    db.expire_all()  # fetch trigger-allocated codes before serializing


def generate_rows(settings, rules, start, end):
    return resolve_design_rows(settings, rules, days(start, end), start)


@router.post('/{mode}/generate')
@authen.employee
def generate(mode:Mode,payload:GenerateInput,reusable:bool=False,db:Session=Depends(get_db),actor:Employees = None):
    access(db,actor,mode)
    if reusable:
        d=db.get(ScheduleDesign,resolve_code(db,"schedule_template",payload.schedule_template_code))
        if d is None: raise HTTPException(404,"Design not found")
    else: d=get_design(db,actor,mode,payload.schedule_template_code)
    if not d.is_active: raise HTTPException(400,'Design is inactive')
    info=design_data(db,d)
    return {'design_version':d.version,'items':generate_rows(d.settings,info['items'],payload.start,payload.end)}


@router.delete('/{mode}/designs/{schedule_template_code}')
@dedicated_history
@authen.employee
def delete_design(mode:Mode,schedule_template_code:str,expected_version:int,request:Request,db:Session=Depends(get_db),actor:Employees=None):
    from sqlalchemy import inspect
    from app.models.attendance_schedule import AttendanceSchedule
    access(db,actor,mode)
    d=get_design(db,actor,mode,schedule_template_code,write=True)
    if d.version != expected_version: raise HTTPException(409,'Design changed; reopen it')
    if inspect(db.connection()).has_table('at_schedule') and db.scalar(select(AttendanceSchedule.schedule_code).where(AttendanceSchedule.source_schedule_template_code==d.schedule_template_code).limit(1)) is not None:
        raise HTTPException(409,'Template is in use; deactivate instead')
    before=design_data(db,d)
    try:
        db.execute(delete(ScheduleDesignItem).where(ScheduleDesignItem.schedule_template_code==d.schedule_template_code))
        db.delete(d)
        _audit(db,actor,request,'SCHEDULE_TEMPLATE_DELETED',schedule_template_code,before,{},'User requested deletion')
        db.commit()
    except IntegrityError as e:
        db.rollback(); raise HTTPException(409,'Template is in use') from e
    return {'deleted':True}


@router.patch('/{mode}/shift-template-actions/{shift_id}/{action}')
@authen.employee
def manage_shift_template(mode:Mode,shift_id:str,action:str,db:Session=Depends(get_db),actor:Employees=None):
    from app.services.scheduling.shift_template import ShiftTemplateService
    access(db,actor,mode)
    code=resolve_code(db,'shift_template',shift_id)
    row=ShiftTemplateService.get_shift_by_id(db,code)
    require_template_owner(db,actor,row.created_by,mode=mode)
    if action not in ('activate','deactivate','delete'):
        raise HTTPException(400,'Invalid action')
    if action in ('delete','deactivate'):
        for rule in db.scalars(select(ScheduleDesignItem)):
            if (rule.rule.get('shift_template_code') or rule.rule.get('shift_code')) == code:
                raise HTTPException(409,'Shift template is referenced by a schedule template')
    handler={'activate':ShiftTemplateService.activate_shift,'deactivate':ShiftTemplateService.deactivate_shift,'delete':ShiftTemplateService.delete_shift}[action]
    handler(db,code,actor.employee_code)
    return {'success':True}
