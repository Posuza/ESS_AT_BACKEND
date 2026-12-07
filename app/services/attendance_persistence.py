# ESS_FINAL_SCHEMA_STAGE_V1
from sqlalchemy import select, insert, Table, MetaData, inspect, literal
from uuid import uuid4
from fastapi import HTTPException
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from app.models.time_record import TimeRecord
from app.models.time_checkout import TimeCheckout

def attendance_type(legacy, assignment_code=None):
    if assignment_code: return 'GROUP_ASSIGNMENT'
    if legacy == 'MULTI_GROUP_ASSIGNMENT':
        raise HTTPException(403, 'Automatic group attendance requires a matched assignment')
    return {'REGISTERED':'SPECIFIED','UNREGISTERED':'UNSPECIFIED','SPECIFIED':'SPECIFIED','UNSPECIFIED':'UNSPECIFIED','GROUP_ASSIGNMENT':'GROUP_ASSIGNMENT','OTHER':'OTHER'}.get(legacy,'OTHER')

def stage_checkin(db, values):
    values=dict(values)
    revision=values.pop('emp_shift_log_code',None)
    if values.get('emp_shift_code') and not revision:
        raise HTTPException(409,'Missing original shift revision')
    record=TimeRecord(**values)
    db.add(record); db.flush()
    if revision:
        metadata=MetaData()
        history=Table('at_emp_shift_log',metadata,autoload_with=db.connection())
        logs=Table('at_time_record_log',metadata,autoload_with=db.connection())
        if not db.execute(select(literal(1)).select_from(history).where(history.c.emp_shift_log_code==revision,history.c.emp_shift_code==record.emp_shift_code)).first():
            raise HTTPException(409,"Invalid original shift revision")
        payload=dict(emp_shift_log_code=revision,source='PUNCH_REVISION')
        from sqlalchemy import JSON
        if not isinstance(logs.c.after_data.type,JSON):
            payload=json.dumps(payload)
        db.execute(insert(logs).values(time_record_log_code=uuid4().hex,time_record_code=record.time_record_code,emp_shift_code=record.emp_shift_code,employee_code=record.employee_code,action='CREATE',after_data=payload,change_reason='Original shift revision',changed_by=record.created_by,changed_at=datetime.now(ZoneInfo('Asia/Bangkok')).replace(tzinfo=None)))

    return record

def stage_checkout(db,row):
    db.add(row);db.flush();return row

def apply_final_checkout(record,row,actor):
    for key in ('checkout','checkout_location_type','checkout_location_id','checkout_lat','checkout_lng','checkout_remark','checkout_location_status','checkout_location_assignment_code'):
        setattr(record,key,getattr(row,key))
    record.images_checkout_1=row.image_path
    record.images_checkout_2=None
    record.updated_by=actor

def archived_shift_revision(db,record_code):
    metadata=MetaData()
    logs=Table('at_time_record_log',metadata,autoload_with=db.connection())
    stmt=select(logs.c.after_data).where(logs.c.time_record_code==record_code,logs.c.action=='CREATE').order_by(logs.c.changed_at,logs.c.time_record_log_code)
    for raw in db.scalars(stmt):
        data=json.loads(raw) if isinstance(raw,str) else raw
        if isinstance(data,dict) and data.get('source')=='PUNCH_REVISION':
            return data.get('emp_shift_log_code')
    if inspect(db.connection()).has_table('at_attendance_schema_migration_archive'):
        archive=Table('at_attendance_schema_migration_archive',metadata,autoload_with=db.connection())
        raw=db.execute(select(archive.c.original_data).where(archive.c.source_table=='at_time_record',archive.c.record_code==record_code)).scalar_one_or_none()
        if raw:
            return (json.loads(raw) if isinstance(raw,str) else raw).get('emp_shift_log_code')
    return None

# ESS_CANONICAL_ATTENDANCE_TYPE_V1
