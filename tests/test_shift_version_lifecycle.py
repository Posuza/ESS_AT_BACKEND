from datetime import datetime, date
from unittest.mock import patch
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, MetaData, select, insert
from sqlalchemy.orm import Session
from app.models.group_scheduling import group_shift, calendar_item
from app.schemas.group_scheduling import GroupShiftCreate
from app.services.scheduling.group_configuration import shift_create

def payload(version,day,**kw):
    values=dict(group_shift_code=f"A-FULL-V{version}",version=f"V{version}",work_period="FULL",duration_type=24,shift_name="Office",plan_check_in="08:00",plan_check_out="17:00",ot_type="NONE",effective_at=day+"T00:00:00")
    values.update(kw)
    return GroupShiftCreate(**values)

def test_version_lifecycle_and_calendar_guard():
    engine=create_engine("sqlite://")
    metadata=MetaData()
    shifts=group_shift.to_metadata(metadata)
    calendar=calendar_item.to_metadata(metadata)
    try:
        metadata.create_all(engine)
        with Session(engine) as db, patch("app.services.scheduling.group_configuration.writer_lock"), patch("app.services.scheduling.group_configuration.now",return_value=datetime(2027,1,1)):
            with pytest.raises(HTTPException):
                shift_create(db,payload(2,"2027-01-01"),"ADMIN")
            db.rollback()
            shift_create(db,payload(1,"2027-01-01"),"ADMIN")
            db.execute(insert(calendar).values(calendar_item_code="CI1",work_date=date(2027,1,5),employee_group_code="WC1",day_type="WORK_FULL",group_shift_code="A-FULL-V1"))
            db.commit()
            with pytest.raises(HTTPException) as error:
                shift_create(db,payload(2,"2027-01-05"),"ADMIN")
            assert error.value.status_code==409
            db.rollback()
            assert db.scalar(select(shifts.c.terminated_at)) is None
            shift_create(db,payload(2,"2027-01-06",plan_check_in="09:00"),"ADMIN")
            old,new=db.execute(select(shifts).order_by(shifts.c.version)).mappings().all()
            assert old["terminated_at"]==datetime(2027,1,6)
            assert old["plan_check_in"].hour==8
            assert new["plan_check_in"].hour==9 and new["terminated_at"] is None
            assert db.scalar(select(calendar.c.group_shift_code))=="A-FULL-V1"
            with pytest.raises(HTTPException):
                shift_create(db,payload(4,"2027-01-07"),"ADMIN")
            db.rollback()
    finally:
        engine.dispose()
