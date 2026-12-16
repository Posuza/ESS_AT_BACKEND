from datetime import datetime
import pytest
from fastapi import HTTPException
from app.services.scheduling.schedule_resolver import apply_adjustments

def d(day,hour):
    return datetime(2027,1,day,hour)

def row(code,kind,source,target,a,b,c,e):
    return dict(adjustment_code=code,adjustment_type=kind,
                from_calendar_item_code=source,to_calendar_item_code=target,
                from_start_at=a,from_end_at=b,to_start_at=c,to_end_at=e,
                ot_mode=None,ot_duration=None)

def test_used_swap_remaining_day_off_replacement():
    first=row("ADJ1","DAY_SWAP","CI12","CI5",d(12,8),d(12,17),d(5,8),d(5,17))
    first["is_used"]=1
    correction=row("ADJ2","OFF_DAY_SWAP","CI12","CI14",d(12,8),d(12,17),d(14,8),d(14,17))
    changes=[first,correction]
    assert apply_adjustments("CI5",[],[],changes)[0]==[(d(5,8),d(5,17))]
    assert apply_adjustments("CI12",[(d(12,8),d(12,17))],[],changes)[0]==[(d(12,8),d(12,17))]
    assert apply_adjustments("CI14",[(d(14,8),d(14,17))],[],changes)[0]==[]
    assert first["is_used"]==1

def test_second_correction_cannot_reuse_same_day_off():
    first=row("ADJ1","DAY_SWAP","CI12","CI5",d(12,8),d(12,17),d(5,8),d(5,17))
    correction=row("ADJ2","OFF_DAY_SWAP","CI12","CI14",d(12,8),d(12,17),d(14,8),d(14,17))
    duplicate=row("ADJ3","OFF_DAY_SWAP","CI12","CI15",d(12,8),d(12,17),d(15,8),d(15,17))
    with pytest.raises(HTTPException):
        apply_adjustments("CI12",[(d(12,8),d(12,17))],[],[first,correction,duplicate])

def test_adjustment_can_remove_previously_added_work():
    first=row("ADJ1","DAY_SWAP","CI12","CI5",d(12,8),d(12,17),d(5,8),d(5,17))
    leave=row("ADJ2","LEAVE","CI5",None,d(5,8),d(5,9),None,None)
    assert apply_adjustments("CI5",[],[],[first,leave])[0]==[(d(5,9),d(5,17))]
