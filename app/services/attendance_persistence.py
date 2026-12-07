# ESS_FINAL_SCHEMA_STAGE_V1
from sqlalchemy import text, inspect
from uuid import uuid4
from fastapi import HTTPException
import json
from datetime import datetime, timezone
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
        if not db.execute(text("SELECT 1 FROM at_emp_shift_log WHERE emp_shift_log_code=:r AND emp_shift_code=:s"),dict(r=revision,s=record.emp_shift_code)).first():
            raise HTTPException(409,"Invalid original shift revision")
        db.execute(text("INSERT INTO at_time_record_log(time_record_log_code,time_record_code,emp_shift_code,employee_code,action,after_data,change_reason,changed_by,changed_at) VALUES(:id,:c,:s,:e,'CREATE',:j,'Original shift revision',:u,:t)"),dict(id=uuid4().hex,c=record.time_record_code,s=record.emp_shift_code,e=record.employee_code,j=json.dumps(dict(emp_shift_log_code=revision,source='PUNCH_REVISION')),u=record.created_by,t=datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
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
    for raw in db.execute(text("SELECT after_data FROM at_time_record_log WHERE time_record_code=:c AND action='CREATE' ORDER BY changed_at,time_record_log_code"),{'c':record_code}).scalars():
        data=json.loads(raw)
        if data.get('source')=='PUNCH_REVISION':
            return data.get('emp_shift_log_code')
    if inspect(db.connection()).has_table('at_attendance_schema_migration_archive'):
        raw=db.execute(text("SELECT original_data FROM at_attendance_schema_migration_archive WHERE source_table='at_time_record' AND record_code=:c"),{'c':record_code}).scalar_one_or_none()
        if raw:
            return json.loads(raw).get('emp_shift_log_code')
    return None

# ESS_CANONICAL_ATTENDANCE_TYPE_V1
