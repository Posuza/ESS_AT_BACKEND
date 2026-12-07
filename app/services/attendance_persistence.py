# ESS_FINAL_SCHEMA_STAGE_V1
from sqlalchemy import text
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
        db.execute(text("INSERT INTO at_attendance_schema_migration_archive(source_table,record_code,original_data,archived_at) VALUES ('at_time_record',:c,:j,:t)"),dict(c=record.time_record_code,j=json.dumps(dict(emp_shift_log_code=revision,emp_shift_code=record.emp_shift_code,source='PUNCH_REVISION')),t=datetime.now(timezone.utc).isoformat()))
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
    return db.execute(text("SELECT json_extract(original_data,'$.emp_shift_log_code') FROM at_attendance_schema_migration_archive WHERE source_table='at_time_record' AND record_code=:c"),{'c':record_code}).scalar_one_or_none()

# ESS_CANONICAL_ATTENDANCE_TYPE_V1
