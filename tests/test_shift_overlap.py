"""Overlap checks for resolved group schedules (no retired materialized shifts)."""
import pytest
from fastapi import HTTPException
from app.services.scheduling.schedule_resolver import check_cross_day_overlap

def schedule(start,end,employee="E1",ot=False):
    interval=[dict(start_at=start,end_at=end)]
    return dict(employee_code=employee,work_periods=[] if ot else interval,overtime_periods=interval if ot else [])

def test_overnight_overlap_and_adjacent_boundary():
    night=schedule("2027-01-01T20:00","2027-01-02T08:00")
    with pytest.raises(HTTPException) as error:
        check_cross_day_overlap(night,schedule("2027-01-02T06:00","2027-01-02T14:00"))
    assert error.value.status_code==409
    check_cross_day_overlap(night,schedule("2027-01-02T08:00","2027-01-02T17:00"))
    check_cross_day_overlap(night,schedule("2027-01-02T06:00","2027-01-02T14:00","E2"))
    check_cross_day_overlap(night,None)

def test_fixed_ot_overlap():
    ot=schedule("2027-01-01T22:00","2027-01-02T02:00",ot=True)
    with pytest.raises(HTTPException):
        check_cross_day_overlap(ot,schedule("2027-01-02T01:00","2027-01-02T08:00"))
