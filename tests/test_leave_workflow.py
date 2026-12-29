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
        "CREATE TABLE at_emp_shift_adjustment (adjustment_code TEXT PRIMARY KEY, assignment_code TEXT, adjustment_type TEXT, from_calendar_item_code TEXT, from_start_at DATETIME, from_end_at DATETIME, to_calendar_item_code TEXT, to_start_at DATETIME, to_end_at DATETIME, ot_mode TEXT, ot_duration INTEGER, reason TEXT, created_by TEXT, created_at DATETIME, updated_by TEXT, updated_at DATETIME)",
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
    assert "is_used" not in row
    db.execute(text("UPDATE at_time_record SET checkout='2027-01-04 13:05:00'"))
    db.commit()
    # Readiness/check-in/checkout no longer prevents a prospective team edit.
    writes.adjustment_update(db,row["adjustment_code"],payload("12:00","17:00"),"TEAM",{"E1"})
    # An already elapsed interval still requires an authorized HR correction.
    with pytest.raises(HTTPException):
        writes.adjustment_update(db,row["adjustment_code"],payload("08:00","17:00"),"TEAM",{"E1"})
    db.rollback()
    writes.adjustment_update(db,row["adjustment_code"],payload("08:00","17:00"),"HR",hr_correction=True)
    assert report_leave(db,after.snapshot)["leave_minutes"]==540
    assert after.planned_end_at==datetime(2027,1,4,17)
    writes.adjustment_cancel(db,row["adjustment_code"],"","HR",hr_correction=True)
    mark_group_schedule_used(db,after.snapshot,"E1")
    legacy={**after.snapshot}
    legacy.pop("attendance_adjustment_codes")
    legacy.pop("independent_leave")
    mark_group_schedule_used(db,legacy,"E1")
    assert report_leave(db,after.snapshot)["leave_minutes"]==0
    assert db.execute(text("SELECT count(*) FROM at_emp_shift_log")).scalar_one()==4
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


def test_legacy_punch_codes_do_not_require_a_live_personal_row(db):
    legacy=dict(assignment_code="EGA1",group_shift_code="S-FULL-V1",
                adjustment_codes=["CANCELLED-ADJUSTMENT"])
    mark_group_schedule_used(db,legacy,"E1")
    assert db.execute(text("SELECT is_used FROM at_employee_group_assignment")).scalar_one()==1


def test_swap_into_off_day_is_reporting_only(db):
    off=date(2027,1,5)
    _, old=plan(db)
    db.execute(text("INSERT INTO at_work_readiness VALUES ('E1','2027-01-04')"))
    db.execute(text("INSERT INTO at_time_record VALUES ('E1','2027-01-04','2027-01-04 08:00:00','2027-01-04 17:00:00')"))
    db.commit()
    request=AdjustmentCreate(assignment_code="EGA1",adjustment_type="DAY_SWAP",
        from_calendar_item_code="CI1",from_start_at="2027-01-04T08:00:00",from_end_at="2027-01-04T17:00:00",
        to_calendar_item_code="CI2",to_start_at="2027-01-05T08:00:00",to_end_at="2027-01-05T17:00:00",reason="Swap")
    row=writes.adjustment_create(db,request,"HR",hr_correction=True)
    resolved, source=plan(db)
    received, target=plan(db,off)
    assert resolved["work_periods"]==[] and received["work_periods"]
    assert source.day_type=="WORK" and target.day_type=="OFF"
    assert source.planned_start_at==old.planned_start_at
    assert source.snapshot["checkin_open_at"]==old.snapshot["checkin_open_at"]
    assert target.planned_start_at is None
    assert report_leave(db,old.snapshot)["expected_work_periods"]==[]
    assert report_leave(db,target.snapshot)["expected_work_without_master_punch_permission"]
    assert reads.resolve_attendance_schedule(db,"E1",DAY)["work_periods"]==old.snapshot["work_periods"]
    writes.adjustment_cancel(db,row["adjustment_code"],"","HR",hr_correction=True)
    assert report_leave(db,old.snapshot)["expected_work_periods"]==old.snapshot["work_periods"]


def test_ot_add_change_cancel_does_not_change_punch_window_or_require_readiness(db):
    _, before=plan(db)
    db.execute(text("INSERT INTO at_work_readiness VALUES ('E1','2027-01-04')"))
    db.execute(text("INSERT INTO at_time_record VALUES ('E1','2027-01-04','2027-01-04 08:00:00','2027-01-04 09:00:00')"))
    db.commit()
    add=AdjustmentCreate(assignment_code="EGA1",adjustment_type="OT_ADD",from_calendar_item_code="CI1",
        to_calendar_item_code="CI1",to_start_at="2027-01-04T17:00",to_end_at="2027-01-04T19:00",
        ot_mode="FIXED",ot_duration=120,reason="Record OT")
    row=writes.adjustment_create(db,add,"TEAM",{"E1"})
    overlay, punch=plan(db)
    assert overlay["ot_type"]=="FIXED"
    assert punch.snapshot["ot_type"]=="NONE" and punch.snapshot["overtime_periods"]==[]
    from app.services.attendance_overtime import calculate_snapshot_overtime_minutes
    assert calculate_snapshot_overtime_minutes(work_date=DAY,checkin="08:00",checkout="19:00",snapshot=punch.snapshot)==0
    assert punch.snapshot["checkout_close_at"]==before.snapshot["checkout_close_at"]
    assert report_leave(db,before.snapshot)["expected_ot_type"]=="FIXED"
    change=AdjustmentCreate(assignment_code="EGA1",adjustment_type="OT_CHANGE",from_calendar_item_code="CI1",
        from_start_at="2027-01-04T17:00",from_end_at="2027-01-04T19:00",
        to_calendar_item_code="CI1",to_start_at="2027-01-04T17:00",to_end_at="2027-01-04T20:00",
        ot_mode="FIXED",ot_duration=180,reason="Extend OT")
    second=writes.adjustment_create(db,change,"TEAM",{"E1"})
    with pytest.raises(HTTPException,match="Later adjustments depend"):
        writes.adjustment_cancel(db,row["adjustment_code"],"","HR",hr_correction=True)
    db.rollback()
    writes.adjustment_cancel(db,second["adjustment_code"],"","TEAM",{"E1"})
    writes.adjustment_cancel(db,row["adjustment_code"],"","TEAM",{"E1"})
    assert report_leave(db,before.snapshot)["expected_ot_type"]=="NONE"


def test_invalid_personal_chain_never_blocks_master_attendance(db,monkeypatch):
    # Simulate a legacy invalid overlapping adjustment.
    db.execute(text("INSERT INTO at_emp_shift_adjustment (adjustment_code,assignment_code,adjustment_type,from_calendar_item_code,to_calendar_item_code,from_start_at,from_end_at,to_start_at,to_end_at) VALUES ('BAD','EGA1','TIME_CHANGE','CI1','CI1','2027-01-04 08:00:00','2027-01-04 09:00:00','2027-01-04 10:00:00','2027-01-04 11:00:00')"))
    with pytest.raises(HTTPException):
        reads.resolve_schedule(db,"E1",DAY)
    master=reads.resolve_attendance_schedule(db,"E1",DAY)
    from app.services import location_authorization
    from app.services.scheduling.attendance_schedule import published_plans
    monkeypatch.setattr(location_authorization,"uses_direct_locations",lambda db:False)
    frozen=published_plans(db,"E1",DAY)[0]
    assert frozen.day_type=="WORK" and frozen.planned_start_at==datetime(2027,1,4,8)
    result=report_leave(db,frozen.snapshot)
    assert result["adjustment_report_conflict"]
    assert result["expected_work_periods"]==master["work_periods"]


def test_time_change_records_never_change_master_punch_plan(db):
    before=group_plans(reads.resolve_attendance_schedule(db,"E1",DAY),"E1",DAY)[0]
    request=AdjustmentCreate(assignment_code="EGA1",adjustment_type="TIME_CHANGE",
        from_calendar_item_code="CI1",from_start_at="2027-01-04T13:00",from_end_at="2027-01-04T17:00",
        to_calendar_item_code="CI1",to_start_at="2027-01-04T13:00",to_end_at="2027-01-04T15:00",reason="Time change")
    writes.adjustment_create(db,request,"TEAM",{"E1"})
    result,punch=plan(db)
    assert result["work_periods"][-1]["end_at"].endswith("15:00:00")
    assert punch.planned_end_at==before.planned_end_at
    assert report_leave(db,before.snapshot)["expected_work_periods"]==result["work_periods"]

def test_off_day_replacement_and_partial_time_swap_stay_reporting_only(db):
    off=date(2027,1,5)
    later=date(2027,1,6)
    request=AdjustmentCreate(assignment_code="EGA1",adjustment_type="DAY_SWAP",
        from_calendar_item_code="CI1",from_start_at="2027-01-04T08:00",from_end_at="2027-01-04T17:00",
        to_calendar_item_code="CI2",to_start_at="2027-01-05T08:00",to_end_at="2027-01-05T17:00",reason="Swap")
    first=writes.adjustment_create(db,request,"HR",hr_correction=True)
    replacement=AdjustmentCreate(assignment_code="EGA1",adjustment_type="OFF_DAY_SWAP",
        from_calendar_item_code="CI1",from_start_at="2027-01-04T08:00",from_end_at="2027-01-04T17:00",
        to_calendar_item_code="CI3",to_start_at="2027-01-06T08:00",to_end_at="2027-01-06T17:00",reason="Move swapped day off")
    second=writes.adjustment_create(db,replacement,"HR",hr_correction=True)
    assert plan(db)[0]["work_periods"]
    assert plan(db,off)[1].day_type=="OFF"
    adjusted,punch=plan(db,later)
    assert not adjusted["work_periods"] and punch.day_type=="WORK"
    writes.adjustment_cancel(db,second["adjustment_code"],"","HR",hr_correction=True)
    writes.adjustment_cancel(db,first["adjustment_code"],"","HR",hr_correction=True)
    partial=AdjustmentCreate(assignment_code="EGA1",adjustment_type="TIME_SWAP",
        from_calendar_item_code="CI1",from_start_at="2027-01-04T13:00",from_end_at="2027-01-04T17:00",
        to_calendar_item_code="CI2",to_start_at="2027-01-05T13:00",to_end_at="2027-01-05T17:00",reason="Partial swap")
    writes.adjustment_create(db,partial,"TEAM",{"E1"})
    adjusted,punch=plan(db)
    assert adjusted["work_periods"][-1]["end_at"].endswith("13:00:00")
    assert punch.planned_end_at==datetime(2027,1,4,17)
    assert plan(db,off)[1].day_type=="OFF"


@pytest.mark.parametrize(
    "master_mode, master_duration, kind, source, target, expected_mode, expected_end, authorized_minutes",
    [
        ("FIXED", 120, "OT_CHANGE", ("17:00", "19:00"), ("17:00", "21:00"), "FIXED", "21:00:00", 120),
        ("FIXED", 120, "OT_CANCEL", ("17:00", "19:00"), None, "NONE", None, 120),
        ("FLEXIBLE", None, "OT_CANCEL", None, None, "NONE", None, 180),
    ],
)
def test_master_ot_authorization_and_recorded_minutes_survive_personal_adjustments(
        db, monkeypatch, master_mode, master_duration, kind, source, target,
        expected_mode, expected_end, authorized_minutes):
    """Changing/cancelling personal OT is a reporting update only, even after checkout."""
    from types import SimpleNamespace
    from app.services import location_authorization
    from app.services.attendance_overtime import recorded_overtime_minutes
    from app.services.scheduling.attendance_schedule import published_plans

    monkeypatch.setattr(location_authorization, "uses_direct_locations", lambda db: False)
    db.execute(text("UPDATE at_group_shift SET ot_type=:mode, ot_duration=:duration"),
               {"mode": master_mode, "duration": master_duration})
    db.commit()
    before = published_plans(db, "E1", DAY)[0]
    db.execute(text("INSERT INTO at_work_readiness VALUES ('E1','2027-01-04')"))
    db.execute(text("INSERT INTO at_time_record VALUES ('E1','2027-01-04','2027-01-04 08:00:00','2027-01-04 20:00:00')"))
    mark_group_schedule_used(db, before.snapshot, "E1")
    db.commit()

    record = SimpleNamespace(work_date=DAY, checkin=datetime(2027, 1, 4, 8),
                             checkout=datetime(2027, 1, 4, 20))
    assert recorded_overtime_minutes(db, record, before.snapshot) == authorized_minutes
    values = dict(assignment_code="EGA1", adjustment_type=kind,
                  from_calendar_item_code="CI1", reason="Personal reporting correction",
                  ot_mode="NONE")
    if source:
        values.update(from_start_at=f"{DAY}T{source[0]}", from_end_at=f"{DAY}T{source[1]}")
    if target:
        values.update(to_calendar_item_code="CI1", to_start_at=f"{DAY}T{target[0]}",
                      to_end_at=f"{DAY}T{target[1]}", ot_mode="FIXED", ot_duration=240)
    adjustment = writes.adjustment_create(db, AdjustmentCreate(**values), "HR", hr_correction=True)

    after = published_plans(db, "E1", DAY)[0]
    # Neither the published master session nor its recording windows may
    # change, regardless of the personal OT record or attendance history.
    assert after.snapshot == before.snapshot
    assert recorded_overtime_minutes(db, record, after.snapshot) == authorized_minutes
    report = report_leave(db, after.snapshot)
    assert report["expected_ot_type"] == expected_mode
    assert report["report_adjustment_codes"] == [adjustment["adjustment_code"]]
    if expected_end:
        assert report["expected_overtime_periods"][-1]["end_at"].endswith(expected_end)
    else:
        assert report["expected_overtime_periods"] == []
    assert db.execute(text("SELECT count(*) FROM at_work_readiness")).scalar_one() == 1
    assert str(db.execute(text("SELECT checkout FROM at_time_record")).scalar_one()) == "2027-01-04 20:00:00"
    assert db.execute(text("SELECT count(*) FROM at_emp_shift_log")).scalar_one() == 1
    writes.adjustment_cancel(db, adjustment["adjustment_code"], "", "HR", hr_correction=True)
    assert published_plans(db, "E1", DAY)[0].snapshot == before.snapshot
    assert report_leave(db, before.snapshot)["expected_ot_type"] == master_mode
