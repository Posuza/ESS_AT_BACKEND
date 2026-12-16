from datetime import date, datetime
from app.services.attendance_window import group_window_snapshot

def test_day_window():
    day=date(2027,1,4)
    rules=group_window_snapshot(day,[{"start_at":"2027-01-04T08:00:00","end_at":"2027-01-04T17:00:00"}],[],24)
    assert rules["checkin_open_at"]=="2027-01-04T05:00:00"
    assert rules["checkout_open_at"]==rules["checkin_open_at"]
    assert rules["checkout_close_at"]=="2027-01-04T23:59:59.999999"

def test_overnight_window():
    rules=group_window_snapshot(date(2027,1,4),[{"start_at":"2027-01-04T20:00:00","end_at":"2027-01-05T05:00:00"}],[],48)
    assert rules["checkout_close_at"]=="2027-01-05T23:59:59.999999"

def test_pre_shift_ot():
    rules=group_window_snapshot(date(2027,1,4),[{"start_at":"2027-01-04T08:00:00","end_at":"2027-01-04T17:00:00"}],[{"start_at":"2027-01-04T06:00:00","end_at":"2027-01-04T08:00:00"}],24)
    assert rules["checkin_open_at"]=="2027-01-04T03:00:00"

def test_off_day():
    assert not group_window_snapshot(date(2027,1,4),[],[],24)["attendance_rules_configured"]
