# ESS_FINAL_SCHEMA_STAGE_V1
from app.core.table_registry import get_table
from sqlalchemy import select, insert, update, case, Table, MetaData, inspect, literal, DateTime, Integer
from uuid import uuid4
from fastapi import HTTPException
import json
from datetime import datetime, date, time, timedelta, timezone
from zoneinfo import ZoneInfo
from app.models.time_record import TimeRecord
from app.models.time_checkout import TimeCheckout

def attendance_type(legacy, assignment_code=None):
    if assignment_code: return 'GROUP_ASSIGNMENT'
    if legacy == 'MULTI_GROUP_ASSIGNMENT':
        raise HTTPException(403, 'Automatic group attendance requires a matched assignment')
    return {'REGISTERED':'SPECIFIED','UNREGISTERED':'UNSPECIFIED','SPECIFIED':'SPECIFIED','UNSPECIFIED':'UNSPECIFIED','GROUP_ASSIGNMENT':'GROUP_ASSIGNMENT','OTHER':'OTHER'}.get(legacy,'OTHER')

def stage_checkin(db, values):
    from app.core.code_sequences import writer_lock
    writer_lock(db)
    values=dict(values)
    # Legacy wire key is accepted but never required for live attendance.
    values.pop('emp_shift_log_code', None)
    snapshot = None
    if values.get('emp_shift_code'):
        from app.services.scheduling.attendance_schedule import resolve_attendance_plan
        work_date = values['work_date']
        if not isinstance(work_date, date):
            work_date = date.fromisoformat(str(work_date))
        plan = resolve_attendance_plan(db, values['employee_code'], work_date,
                                       session_id=values['emp_shift_code'])
        if not plan or plan.day_type != 'WORK':
            raise HTTPException(409, 'Attendance requires an active matching WORK shift')
        snapshot = plan.snapshot
        if snapshot and snapshot.get('assignment_code'):
            if not snapshot.get('attendance_rules_configured'):
                raise HTTPException(409,'Group attendance rules are not configured')
            values.update(planned_start_at=plan.planned_start_at,
                          planned_end_at=plan.planned_end_at,
                          planned_day_type=plan.day_type,
                          planned_work_mode=plan.work_mode,
                          planned_overtime_mode=snapshot.get('overtime_mode'),
                          planned_overtime_start_at=datetime.fromisoformat(snapshot['overtime_start_at']) if snapshot.get('overtime_start_at') else None,
                          planned_overtime_end_at=datetime.fromisoformat(snapshot['overtime_end_at']) if snapshot.get('overtime_end_at') else None)
    record=TimeRecord(**values)
    db.add(record); db.flush()
    if snapshot is not None:
        # Capture the actual rules on the attendance record's own audit trail.
        # No foreign key or lookup into employee-shift history is needed.
        logs=get_table(db,'at_time_record_log')
        payload = json.loads(json.dumps({'source': 'PUNCH_SNAPSHOT', 'snapshot': snapshot}, default=str))
        from sqlalchemy import JSON
        if not isinstance(logs.c.after_data.type,JSON):
            payload=json.dumps(payload, ensure_ascii=False)
        db.execute(insert(logs).values(**({} if isinstance(logs.c.time_record_log_code.type, Integer) else {'time_record_log_code': uuid4().hex}),time_record_code=record.time_record_code,emp_shift_code=record.emp_shift_code,employee_code=record.employee_code,action='CREATE',after_data=payload,change_reason='Attendance shift snapshot',changed_by=record.created_by,changed_at=datetime.now(ZoneInfo('Asia/Bangkok')).replace(tzinfo=None)))

    sync_attendance_lifecycle(db,record.time_record_code)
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
    if not inspect(db.connection()).has_table('at_time_record_log'):
        return None
    logs=get_table(db,'at_time_record_log')
    stmt=select(logs.c.after_data).where(logs.c.time_record_code==record_code,logs.c.action=='CREATE').order_by(logs.c.changed_at,logs.c.time_record_log_code)
    for raw in db.scalars(stmt):
        try:
            data=json.loads(raw) if isinstance(raw,str) else raw
        except (TypeError, ValueError):
            continue
        if isinstance(data,dict) and data.get('source')=='PUNCH_REVISION':
            return data.get('emp_shift_log_code')
    if inspect(db.connection()).has_table('at_attendance_schema_migration_archive'):
        archive=get_table(db,'at_attendance_schema_migration_archive')
        raw=db.execute(select(archive.c.original_data).where(archive.c.source_table=='at_time_record',archive.c.record_code==record_code)).scalar_one_or_none()
        if raw:
            return (json.loads(raw) if isinstance(raw,str) else raw).get('emp_shift_log_code')
    return None

def recorded_attendance_plan(db, record_code, employee_code, work_date, shift_code):
    """Read the snapshot attached to the attendance record, not a live revision."""
    from app.services.scheduling.attendance_schedule import plan_from_snapshot, published_plans
    if not shift_code:
        return None
    if not inspect(db.connection()).has_table('at_time_record_log'):
        return None
    logs = get_table(db, 'at_time_record_log')
    stmt = select(logs.c.after_data).where(
        logs.c.time_record_code == record_code, logs.c.action == 'CREATE'
    ).order_by(logs.c.changed_at, logs.c.time_record_log_code)
    for raw in db.scalars(stmt):
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(data, dict) or data.get('source') != 'PUNCH_SNAPSHOT':
                continue
            snapshot = data['snapshot']
            if (snapshot['emp_shift_code'] == shift_code
                    and snapshot['employee_code'] == employee_code
                    and str(snapshot['work_date']) == str(work_date)):
                return plan_from_snapshot(snapshot, employee_code, work_date)
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    # Compatibility for historical display of older attendance only.
    # Missing archived data must not block the attendance report.
    revision = archived_shift_revision(db, record_code)
    if revision and inspect(db.connection()).has_table('at_emp_shift_log'):
        try:
            plans = published_plans(db, employee_code, work_date, shift_code,
                                    historical=True, log_code=revision)
            return plans[0] if plans else None
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
    return None


# ESS_CANONICAL_ATTENDANCE_TYPE_V1


def sync_attendance_lifecycle(db,record_code):
    """Replace former SQLite punch-usage and parent lifecycle triggers in the write transaction."""
    db.flush()
    records=get_table(db,'at_time_record')
    events=get_table(db,'at_time_checkout')
    parent=db.execute(select(records).where(records.c.time_record_code==record_code)).mappings().one()
    if parent['checkout'] is not None and parent['checkin'] is None:
        raise HTTPException(409,'Checkout requires check-in')
    if parent['emp_shift_code'] is not None:
        day = date.fromisoformat(str(parent['work_date']))
        plan = recorded_attendance_plan(db,record_code,parent['employee_code'],day,parent['emp_shift_code'])
        if not plan or plan.day_type != 'WORK':
            raise HTTPException(409,'Attendance requires a matching recorded WORK snapshot')
        day=date.fromisoformat(str(parent['work_date']))
        def parse(value):
            if value is None: return None
            try:
                if len(str(value))<=8: return datetime.combine(day,time.fromisoformat(str(value)))
                return datetime.fromisoformat(str(value))
            except ValueError as exc:
                raise HTTPException(409,'Invalid attendance timestamp') from exc
        ci,co=parse(parent['checkin']),parse(parent['checkout'])
        if ci and co and co<ci and len(str(parent['checkout']))<=8:
            co+=timedelta(days=1)
        if ci and co and co<ci:
            raise HTTPException(409,'Checkout precedes check-in')
        if ci and not parent['is_deleted'] and parent['is_active']:
            mark_group_schedule_used(db,plan.snapshot or {},parent['employee_code'])
    if parent['is_deleted'] or not parent['is_active']:
        db.execute(update(events).where(events.c.time_record_code==record_code).values(is_active=0,is_deleted=1 if parent['is_deleted'] else events.c.is_deleted))


def mark_group_schedule_used(db,snapshot,employee_code):
    """Lock only the canonical records captured by a successful attendance write.

    No separate commit: rollback of the punch rolls back these usage flags.
    Older snapshots have no canonical assignment identity and are left intact.
    """
    assignment_code = snapshot.get("assignment_code")
    if not assignment_code:
        return
    assignments = get_table(db,"at_employee_group_assignment")
    assignment = db.execute(select(assignments).where(
        assignments.c.assignment_code==assignment_code,
        assignments.c.employee_code==employee_code)).mappings().one_or_none()
    if assignment is None:
        raise HTTPException(409,"Recorded group assignment is missing")
    db.execute(update(assignments).where(
        assignments.c.assignment_code==assignment_code).values(is_used=1))
    shift_code = snapshot.get("group_shift_code")
    if shift_code:
        shifts = get_table(db,"at_group_shift")
        if db.execute(select(shifts.c.group_shift_code).where(
            shifts.c.group_shift_code==shift_code)).scalar_one_or_none() is None:
            raise HTTPException(409,"Recorded group shift is missing")
        db.execute(update(shifts).where(shifts.c.group_shift_code==shift_code).values(is_used=1))
    # Pure leave records do not authorize punches; historical snapshots can
    # still refer to a leave which HR has subsequently corrected or cancelled.
    from app.services.scheduling.leave_records import independent_leave_day, leave_only_session, linked_adjustments
    untyped_legacy = False
    if "attendance_adjustment_codes" in snapshot:
        codes = set(snapshot["attendance_adjustment_codes"])
    elif leave_only_session(snapshot) or (
        "independent_leave" not in snapshot and "adjustments" in snapshot
        and independent_leave_day(snapshot["adjustments"])
    ):
        codes = set()
    elif "adjustments" in snapshot:
        codes = {r["adjustment_code"] for r in snapshot["adjustments"]
                 if r.get("master_compatible") is not False}
    else:
        codes = set(snapshot.get("adjustment_codes") or [])
        untyped_legacy = True
    if codes:
        adjustments = get_table(db,"at_emp_shift_adjustment")
        criteria = (adjustments.c.assignment_code==assignment_code,
                    adjustments.c.adjustment_code.in_(codes))
        rows = db.execute(select(adjustments).where(*criteria)).mappings().all()
        if {r["adjustment_code"] for r in rows} != codes:
            raise HTTPException(409,"Recorded adjustment is missing")
        if untyped_legacy:
            # Older punches may contain codes without the attendance policy.
            # A currently independent leave is not a punch authorization.
            codes -= {r["adjustment_code"] for r in rows
                      if r["adjustment_type"] == "LEAVE"
                      and independent_leave_day(linked_adjustments(
                          db, assignment_code, r["from_calendar_item_code"]))}
        if codes:
            db.execute(update(adjustments).where(
                adjustments.c.assignment_code==assignment_code,
                adjustments.c.adjustment_code.in_(codes)).values(is_used=1))

