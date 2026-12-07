"""Published-session selection for self-service attendance (Bangkok local time)."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from sqlalchemy import select
from app.models.time_record import TimeRecord
from .attendance_schedule import published_plans, resolve_attendance_plan
from .code_lookup import resolve_day_item
from app.services.attendance_window import build_plan_window
from app.services.attendance_window import build_recording_window


def now_local():
    return datetime.now(ZoneInfo('Asia/Bangkok')).replace(tzinfo=None)


def selected_plan(db, employee, day=None, session_id=None, now=None):
    now=now or now_local()
    if session_id is not None:
        if day is None: raise HTTPException(422,'work_date is required with session ID')
        session_id=resolve_day_item(db,employee,day,session_id)
        plan=resolve_attendance_plan(db,employee,day,session_id=session_id)
        if plan is None: raise HTTPException(409,'Published session is no longer available for this employee/date')
        return plan
    days=[day] if day is not None else [now.date()-timedelta(days=1),now.date()]
    plans=[p for d in days for p in published_plans(db,employee,d)]
    candidates=[]
    for p in plans:
        if p.day_type!='WORK': continue
        w=build_recording_window(db,p)
        record=db.scalar(select(TimeRecord).where(TimeRecord.schedule_session_id==p.schedule_session_id))
        # Prefer an eligible unstarted session; then an active checkout; then upcoming shift.
        normal=build_plan_window(db,p)
        rank= (0 if not record and normal.checkin_open<=now<=normal.checkin_close else
               1 if record and not record.is_void and record.checkin and not record.checkout and w.checkout_open<=now<=w.checkout_close else
               2 if not record and w.checkin_open<=now<=w.checkin_close else
               3 if not record and now<w.checkin_open else
               4 if w.start<=now<=w.end else 5)
        if day is None and p.work_date!=now.date() and rank not in (0,1,2,4): continue
        candidates.append((rank,abs((w.start-now).total_seconds()),p.schedule_session_id,p))
    if candidates: return min(candidates,key=lambda x:x[:3])[3]
    target=day or now.date()
    return resolve_attendance_plan(db,employee,target)


def punch_plan(db, employee, day, session_id):
    plans=published_plans(db,employee,day)
    if plans and session_id is None:
        raise HTTPException(409,'Select a published working session before attendance')
    plan = selected_plan(db,employee,day,session_id)
    if plan is None or plan.day_type != 'WORK':
        raise HTTPException(403,'No scheduled working session for attendance')
    return plan


def record_plan(db, record):
    if record.schedule_session_id is not None:
        from app.services.attendance_persistence import archived_shift_revision
        revision=archived_shift_revision(db,record.time_record_code)
        if not revision: raise HTTPException(409,'Attendance has no shift history reference')
        plans=published_plans(db,record.employee_code,record.work_date,record.emp_shift_code,historical=True,log_code=revision)
        if not plans: raise HTTPException(409,'Original published session is missing')
        return plans[0]
    # Never silently attach an old attendance record to a new session.
    if published_plans(db,record.employee_code,record.work_date):
        raise HTTPException(409,'Legacy record needs reviewed session reconciliation before checkout')
    return resolve_attendance_plan(db,record.employee_code,record.work_date)

# ESS_ATTENDANCE_RECORDING_V5
