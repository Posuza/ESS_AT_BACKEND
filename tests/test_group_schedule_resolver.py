from datetime import datetime
from app.services.scheduling.schedule_resolver import apply_adjustments

def d(hour):
    return datetime(2027, 1, 4, hour)

def row(kind, source="CI1", target=None, a=None,b=None,c=None,e=None):
    return dict(adjustment_type=kind,from_calendar_item_code=source,
                to_calendar_item_code=target,from_start_at=a,from_end_at=b,
                to_start_at=c,to_end_at=e,ot_mode=None,ot_duration=None)

def test_hourly_leave_preserves_remaining_work():
    w,o=apply_adjustments("CI1",[(d(8),d(17))],[],
                          [row("LEAVE",a=d(8),b=d(9))])
    assert w==[(d(9),d(17))] and not o

def test_day_swap_removes_source_adds_target():
    r=row("DAY_SWAP",target="CI2",a=d(8),b=d(17),c=d(8),e=d(17))
    assert apply_adjustments("CI1",[(d(8),d(17))],[],[r])[0]==[]
    assert apply_adjustments("CI2",[],[],[r])[0]==[(d(8),d(17))]

def test_ot_add_preserves_base():
    r=row("OT_ADD",target="CI1",c=d(17),e=d(20))
    r.update(ot_mode="FIXED",ot_duration=180)
    assert apply_adjustments("CI1",[(d(8),d(17))],[],[r])==(
        [(d(8),d(17))],[(d(17),d(20))])

def test_midday_leave_splits_work():
    assert apply_adjustments("CI1",[(d(8),d(17))],[],
        [row("LEAVE",a=d(10),b=d(11))])[0]==[(d(8),d(10)),(d(11),d(17))]


def test_mysql_time_values():
    from datetime import time,timedelta
    from app.services.scheduling.schedule_resolver import clock
    assert clock(timedelta(hours=8,minutes=30))==time(8,30)
    assert clock(time(8,30))==time(8,30)
    assert clock("08:30:00")==time(8,30)
