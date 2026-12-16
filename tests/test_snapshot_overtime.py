from datetime import date
from app.services.attendance_overtime import calculate_snapshot_overtime_minutes

DAY=date(2027,1,4)
def minutes(checkin,checkout,rules):
    return calculate_snapshot_overtime_minutes(work_date=DAY,checkin=checkin,checkout=checkout,snapshot=rules)

def test_no_authorization():
    assert minutes("08:00","22:00",{"ot_type":"NONE"})==0

def test_fixed_before_and_after_work():
    rules={"ot_type":"FIXED","overtime_periods":[{"start_at":"2027-01-04T06:00","end_at":"2027-01-04T08:00"},{"start_at":"2027-01-04T17:00","end_at":"2027-01-04T20:00"}]}
    assert minutes("07:00","22:00",rules)==240
    assert minutes("07:00","18:00",rules)==120

def test_flexible_latest_checkout():
    rules={"ot_type":"FLEXIBLE","flexible_ot_start_at":"2027-01-04T17:00"}
    assert [minutes("08:00",co,rules) for co in ("17:00","18:30","20:00","22:00")]==[0,90,180,300]

def test_overnight():
    rules={"ot_type":"FIXED","overtime_periods":[{"start_at":"2027-01-05T05:00","end_at":"2027-01-05T08:00"}]}
    assert minutes("2027-01-04T20:00","2027-01-05T07:00",rules)==120

def test_no_checkout():
    assert minutes("08:00",None,{"ot_type":"FLEXIBLE"})==0
