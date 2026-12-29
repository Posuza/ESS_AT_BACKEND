"""Disposable SQLite integration: leave mutations must not change punch identity."""
from datetime import date, datetime
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.schemas.group_scheduling import AdjustmentCreate, CalendarUpdate
from app.services.scheduling import calendar_assignment as writes, schedule_resolver as reads
from app.services.scheduling.attendance_schedule import group_plans
from app.services.attendance_persistence import mark_group_schedule_used
from app.services.scheduling.leave_records import report_leave

DAY=date(2027,1,4)
NOW=datetime(2027,1,4,9)

@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(writes,"business_now",lambda:NOW)
    monkeypatch.setattr(writes,"business_today",lambda:NOW.date())
    monkeypatch.setattr(reads,"business_now",lambda:NOW)
    engine=create_engine("sqlite://")
    ddl=[
        "CREATE TABLE at_employee_group_assignment (assignment_code TEXT PRIMARY KEY, employee_code TEXT, employee_group_code TEXT, effective_at DATETIME, terminated_at DATETIME, is_active INTEGER, is_used INTEGER, updated_by TEXT, updated_at DATETIME)",
        "CREATE TABLE at_employee_group (employee_group_code TEXT PRIMARY KEY, employee_group_name TEXT, is_active INTEGER)",
        "CREATE TABLE at_calendar_item (calendar_item_code TEXT PRIMARY KEY, work_date DATE, employee_group_code TEXT, day_type TEXT, group_shift_code TEXT, remark TEXT)",
        "CREATE TABLE at_group_shift (group_shift_code TEXT PRIMARY KEY, effective_at DATETIME, terminated_at DATETIME, work_period TEXT, plan_check_in TIME, plan_check_out TIME, ot_type TEXT, ot_duration INTEGER, duration_type INTEGER, shift_name TEXT, version TEXT, is_active INTEGER, is_used INTEGER, updated_by TEXT, updated_at DATETIME)",
        "CREATE TABLE at_emp_shift_adjustment (adjustment_code TEXT PRIMARY KEY, assignment_code TEXT, adjustment_type TEXT, from_calendar_item_code TEXT, from_start_at DATETIME, from_end_at DATETIME, to_calendar_item_code TEXT, to_start_at DATETIME, to_end_at DATETIME, ot_mode TEXT, ot_duration INTEGER, reason TEXT, is_used INTEGER, created_by TEXT, created_at DATETIME, updated_by TEXT, updated_at DATETIME)",
        "CREATE TABLE at_emp_shift_log (emp_shift_log_code TEXT PRIMARY KEY, emp_shift_code TEXT, action TEXT, before_data TEXT, after_data TEXT, change_reason TEXT, changed_by TEXT, changed_at DATETIME)",
        "CREATE TABLE at_time_record (employee_code TEXT, work_date DATE, checkin DATETIME, checkout DATETIME)",
        "CREATE TABLE at_work_readiness (employee_code TEXT, work_date DATE)",
    ]
    with engine.begin() as conn:
        for sql in ddl:
            conn.exec_driver_sql(sql)
        conn.exec_driver_sql("INSERT INTO at_employee_group VALUES ('G1','Office',1)")
        conn.exec_driver_sql("INSERT INTO at_employee_group_assignment VALUES ('EGA1','E1','G1','2027-01-01 00:00:00',NULL,1,0,NULL,NULL)")
        conn.exec_driver_sql("INSERT INTO at_group_shift VALUES ('S-FULL-V1','2027-01-01 00:00:00',NULL,'FULL','08:00:00','17:00:00','NONE',NULL,24,'Office','V1',1,0,NULL,NULL)")
        conn.exec_driver_sql("INSERT INTO at_calendar_item VALUES ('CI1','2027-01-04','G1','WORK_FULL','S-FULL-V1',NULL)")
        conn.exec_driver_sql("INSERT INTO at_calendar_item VALUES ('CI2','2027-01-05','G1','OFF',NULL,NULL)")
        conn.exec_driver_sql("INSERT INTO at_calendar_item VALUES ('CI3','2027-01-06','G1','WORK_FULL','S-FULL-V1',NULL)")
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def payload(start,end,code="CI1",day=DAY):
    return AdjustmentCreate(assignment_code="EGA1",adjustment_type="LEAVE",from_calendar_item_code=code,
        from_start_at=f"{day}T{start}:00",from_end_at=f"{day}T{end}:00",reason="Sick leave")


def plan(db,day=DAY):
    resolved=reads.resolve_schedule(db,"E1",day)
    return resolved,group_plans(resolved,"E1",day)[0]


def test_leave_after_readiness_and_checkin_then_hr_correction(db):
    original, before=plan(db)
    db.execute(text("INSERT INTO at_work_readiness VALUES ('E1','2027-01-04')"))
    db.execute(text("INSERT INTO at_time_record VALUES ('E1','2027-01-04','2027-01-04 08:00:00',NULL)"))
    db.commit()
    row=writes.adjustment_create(db,payload("13:00","17:00"),"TEAM",{"E1"})
    resolved,after=plan(db)
    assert resolved["work_periods"][0]["end_at"].endswith("13:00:00")
    assert after.schedule_session_id==before.schedule_session_id
    assert after.planned_end_at==before.planned_end_at==datetime(2027,1,4,17)
    assert after.snapshot["checkin_close_at"]==before.snapshot["checkin_close_at"]
    mark_group_schedule_used(db,after.snapshot,"E1")
    assert db.execute(text("SELECT is_used FROM at_emp_shift_adjustment")).scalar_one()==0
    db.execute(text("UPDATE at_emp_shift_adjustment SET is_used=1"))
    db.execute(text("UPDATE at_time_record SET checkout='2027-01-04 13:05:00'"))
    db.commit()
    with pytest.raises(HTTPException):
        writes.adjustment_update(db,row["adjustment_code"],payload("12:00","17:00"),"TEAM",{"E1"})
    db.rollback()
    writes.adjustment_update(db,row["adjustment_code"],payload("12:00","17:00"),"HR",hr_correction=True)
    assert db.execute(text("SELECT is_used FROM at_emp_shift_adjustment")).scalar_one()==0
    from json import loads
    old_flag = db.execute(text("SELECT before_data FROM at_emp_shift_log WHERE action='ADJUSTMENT_UPDATE'")).scalar_one()
    assert loads(old_flag)["is_used"]==1
    assert report_leave(db,after.snapshot)["leave_minutes"]==300
    assert after.planned_end_at==datetime(2027,1,4,17)
    writes.adjustment_cancel(db,row["adjustment_code"],"","HR",hr_correction=True)
    mark_group_schedule_used(db,after.snapshot,"E1")
    legacy={**after.snapshot}
    legacy.pop("attendance_adjustment_codes")
    legacy.pop("independent_leave")
    mark_group_schedule_used(db,legacy,"E1")
    assert report_leave(db,after.snapshot)["leave_minutes"]==0
    assert db.execute(text("SELECT count(*) FROM at_emp_shift_log")).scalar_one()==3
    assert str(db.execute(text("SELECT checkout FROM at_time_record")).scalar_one())=="2027-01-04 13:05:00"


def test_full_day_and_off_day_leave_never_change_punch_permission(db):
    row=writes.adjustment_create(db,payload("08:00","17:00"),"HR",hr_correction=True)
    resolved,punch=plan(db)
    assert resolved["work_periods"]==[]
    assert punch.day_type=="WORK" and punch.planned_start_at==datetime(2027,1,4,8)
    assert report_leave(db,punch.snapshot)["leave_minutes"]==540
    off=date(2027,1,5)
    writes.adjustment_create(db,payload("08:00","17:00","CI2",off),"TEAM",{"E1"})
    resolved,punch=plan(db,off)
    assert punch.day_type=="OFF"
    assert not resolved["adjustments"][0]["master_compatible"]
    assert resolved["adjustments"][0]["hr_editable"]
    assert report_leave(db,punch.snapshot)["leave_minutes"]==0


def test_future_master_change_keeps_leave_and_revalidates(db):
    future=date(2027,1,6)
    row=writes.adjustment_create(db,payload("13:00","17:00","CI3",future),"TEAM",{"E1"})
    def update(day_type,shift,expected_type,expected_shift):
        writes.calendar_update(db,"CI3",CalendarUpdate(employee_group_code="G1",work_date=future,
            day_type=day_type,group_shift_code=shift,expected=dict(employee_group_code="G1",work_date=future,
            day_type=expected_type,group_shift_code=expected_shift)), "HR")
    update("OFF",None,"WORK_FULL","S-FULL-V1")
    resolved,punch=plan(db,future)
    assert punch.day_type=="OFF" and not resolved["adjustments"][0]["master_compatible"]
    update("WORK_FULL","S-FULL-V1","OFF",None)
    resolved,punch=plan(db,future)
    assert resolved["adjustments"][0]["master_compatible"]
    assert resolved["adjustments"][0]["adjustment_code"]==row["adjustment_code"]
    assert punch.day_type=="WORK" and report_leave(db,punch.snapshot)["leave_minutes"]==240


def test_legacy_punch_codes_do_not_relock_independent_leave(db):
    row=writes.adjustment_create(db,payload("13:00","17:00"),"HR",hr_correction=True)
    legacy=dict(assignment_code="EGA1",group_shift_code="S-FULL-V1",
                adjustment_codes=[row["adjustment_code"]])
    mark_group_schedule_used(db,legacy,"E1")
    assert db.execute(text("SELECT is_used FROM at_emp_shift_adjustment")).scalar_one()==0
    # A structural dependency must still protect both records on this day.
    db.execute(text("INSERT INTO at_emp_shift_adjustment (adjustment_code,assignment_code,adjustment_type,from_calendar_item_code,is_used) VALUES ('ADJ99','EGA1','TIME_SWAP','CI1',0)"))
    legacy["adjustment_codes"].append("ADJ99")
    mark_group_schedule_used(db,legacy,"E1")
    assert db.execute(text("SELECT is_used FROM at_emp_shift_adjustment ORDER BY adjustment_code")).scalars().all()==[1,1]
