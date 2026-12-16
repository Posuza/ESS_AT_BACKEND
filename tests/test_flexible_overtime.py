from datetime import date, datetime, time
import pytest
from pydantic import ValidationError
from app.schemas.group_scheduling import GroupShiftCreate, AdjustmentCreate
from app.services.attendance_overtime import calculate_overtime_minutes
from app.services.scheduling.schedule_resolver import apply_adjustments

def test_flexible_has_no_cap():
    assert calculate_overtime_minutes(work_date=date(2027,1,4),checkin="08:00:00",
        checkout="2027-01-05T02:00:00",shift_start=time(8),shift_end=time(17),
        overtime_mode="FLEXIBLE",overtime_start=None,overtime_end=None)==540

def test_flexible_shift_rejects_duration():
    values=dict(group_shift_code="A-P1/1-FULL-V2",version="V2",work_period="FULL",
        duration_type=24,shift_name="Office",plan_check_in="08:00",plan_check_out="17:00",
        ot_type="FLEXIBLE",effective_at="2027-01-01T00:00:00")
    assert GroupShiftCreate(**values).ot_duration is None
    with pytest.raises(ValidationError):
        GroupShiftCreate(**values,ot_duration=180)

def test_flexible_adjustment_and_cancel():
    values=dict(assignment_code="EGA1",from_calendar_item_code="CI1",reason="OT")
    add=AdjustmentCreate(**values,adjustment_type="OT_ADD",to_calendar_item_code="CI1",ot_mode="FLEXIBLE")
    cancel=AdjustmentCreate(**values,adjustment_type="OT_CANCEL",ot_mode="NONE")
    work=[(datetime(2027,1,4,8),datetime(2027,1,4,17))]
    assert apply_adjustments("CI1",work,[],[add.model_dump()],return_mode=True)==(work,[],"FLEXIBLE")
    assert apply_adjustments("CI1",work,[],[add.model_dump(),cancel.model_dump()],return_mode=True)==(work,[],"NONE")
