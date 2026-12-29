"""Canonical attendance does not read retired live shift rows."""
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch
from app.services.scheduling import attendance_schedule as schedule
from app.services.scheduling import session_attendance
from app.services.attendance_window import build_recording_window

DAY = date(2027, 1, 4)
EMPLOYEE = "TEST"
def resolved():
    return dict(employee_code=EMPLOYEE,work_date=DAY.isoformat(),assignment_code="EGA1",
                calendar_item_code="CI1",employee_group_code="WC1",group_shift_code="A-FULL-V1",
                shift_name="Day",day_type="WORK",duration_type=24,
                work_periods=[dict(start_at="2027-01-04T08:00:00",end_at="2027-01-04T17:00:00")],
                overtime_periods=[],ot_type="NONE",flexible_ot_start_at=None)

def test_missing_calendar_has_no_session():
    db=Mock()
    with patch("app.services.scheduling.schedule_resolver.resolve_attendance_schedule",return_value=None):
        assert schedule.published_plans(db,EMPLOYEE,DAY)==[]
    db.execute.assert_not_called()

def test_live_virtual_session_without_history():
    db=Mock()
    with patch("app.services.scheduling.schedule_resolver.resolve_attendance_schedule",return_value=resolved()), \
         patch("app.services.location_authorization.uses_direct_locations",return_value=True), \
         patch("app.services.location_authorization.direct_location_payloads",return_value=[]):
        plan=schedule.published_plans(db,EMPLOYEE,DAY)[0]
    db.execute.assert_not_called()
    assert plan.schedule_session_id.startswith("GS")
    assert plan.snapshot["emp_shift_log_code"] is None
    assert plan.snapshot["shift_name"]=="Day"
    assert build_recording_window(db,plan).checkout_close.date()==DAY

def test_checkout_uses_recorded_work_snapshot():
    db=Mock()
    record=SimpleNamespace(time_record_code="tr1",schedule_session_id="GS1",emp_shift_code="GS1",employee_code=EMPLOYEE,work_date=DAY)
    plan=SimpleNamespace(day_type="WORK")
    with patch("app.services.attendance_persistence.recorded_attendance_plan",return_value=plan) as archived:
        assert session_attendance.record_plan(db,record) is plan
    archived.assert_called_once_with(db,"tr1",EMPLOYEE,DAY,"GS1")
