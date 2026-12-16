import pytest
from pydantic import ValidationError
from app.schemas.group_scheduling import CalendarCreate, AssignmentCreate, AdjustmentCreate

def test_calendar_requires_shift_on_workday():
    with pytest.raises(ValidationError):
        CalendarCreate(employee_group_code="WC1",work_date="2027-01-01",day_type="WORK_FULL")
    assert CalendarCreate(employee_group_code="WC1",work_date="2027-01-01",day_type="OFF").group_shift_code is None

def test_assignment_requires_midnight():
    with pytest.raises(ValidationError):
        AssignmentCreate(employee_code="622057",employee_group_code="WC1",effective_at="2027-01-01T08:00:00")

def test_leave_requires_interval():
    with pytest.raises(ValidationError):
        AdjustmentCreate(assignment_code="EGA1",adjustment_type="LEAVE",from_calendar_item_code="CI1",reason="test")
