from datetime import datetime
import pytest
from fastapi import HTTPException
from app.services.scheduling.schedule_resolver import apply_adjustments
from app.schemas.group_scheduling import AdjustmentCreate

def at(hour):
    return datetime(2027,1,20,hour)

def change(code,kind,start,end,target_start=None,target_end=None):
    return dict(adjustment_code=code,adjustment_type=kind,
                from_calendar_item_code="CI1",from_start_at=start,from_end_at=end,
                to_calendar_item_code="CI1" if target_start else None,
                to_start_at=target_start,to_end_at=target_end,
                ot_mode="FIXED" if target_start else "NONE",
                ot_duration=int((target_end-target_start).total_seconds()/60) if target_start else None)

def test_partial_cancel_preserves_other_overtime():
    work,ot=apply_adjustments("CI1",[(at(8),at(17))],[(at(17),at(20))],
                               [change("ADJ1","OT_CANCEL",at(18),at(19))])
    assert work==[(at(8),at(17))]
    assert ot==[(at(17),at(18)),(at(19),at(20))]

def test_change_added_overtime():
    add=change("ADJ9","OT_ADD",None,None,at(17),at(19))
    edit=change("ADJ10","OT_CHANGE",at(17),at(19),at(17),at(20))
    _,ot=apply_adjustments("CI1",[(at(8),at(17))],[],[edit,add])
    assert ot==[(at(17),at(20))]

def test_cancel_missing_interval():
    with pytest.raises(HTTPException):
        apply_adjustments("CI1",[],[],[change("ADJ1","OT_CANCEL",at(17),at(18))])

def test_cancel_schema():
    assert AdjustmentCreate(assignment_code="EGA1",adjustment_type="OT_CANCEL",
        from_calendar_item_code="CI1",from_start_at=at(17),from_end_at=at(18),
        ot_mode="NONE",reason="Cancel overtime").ot_mode=="NONE"
