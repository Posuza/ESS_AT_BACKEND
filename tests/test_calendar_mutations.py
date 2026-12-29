from datetime import datetime
from unittest.mock import patch
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, MetaData, insert, select, func
from sqlalchemy.orm import Session
from app.models.group_scheduling import employee_group, group_shift, calendar_item, employee_group_assignment, emp_shift_adjustment
from app.schemas.group_scheduling import CalendarCreate, CalendarBulkCreate, CalendarUpdate
from app.services.scheduling.calendar_assignment import calendar_bulk_create, calendar_update

def day(value):
    return CalendarCreate(employee_group_code="WC1",work_date=value,day_type="OFF")

def test_duplicate_input():
    with pytest.raises(ValidationError):
        CalendarBulkCreate(items=[day("2027-01-05"),day("2027-01-05")])

def test_atomic_bulk_and_future_edit():
    engine=create_engine("sqlite://")
    md=MetaData()
    g=employee_group.to_metadata(md)
    c=calendar_item.to_metadata(md)
    a=employee_group_assignment.to_metadata(md)
    adj=emp_shift_adjustment.to_metadata(md)
    group_shift.to_metadata(md)
    try:
        md.create_all(engine)
        with Session(engine) as db, patch("app.services.scheduling.calendar_assignment.now",return_value=datetime(2027,1,1)):
            db.execute(insert(g).values(employee_group_code="WC1",employee_group_name="Test",created_by="ADMIN"))
            db.commit()
            rows=calendar_bulk_create(db,[day("2027-01-05"),day("2027-01-06")],"ADMIN")
            assert len(rows)==2
            with pytest.raises(HTTPException):
                calendar_bulk_create(db,[day("2027-01-07"),day("2027-01-05")],"ADMIN")
            assert db.scalar(select(func.count()).select_from(c))==2
            original=day("2027-01-05")
            change=CalendarUpdate(**{**original.model_dump(),"day_type":"HOLIDAY"},expected=original)
            code=rows[0]["calendar_item_code"]
            assert calendar_update(db,code,change,"ADMIN")["day_type"]=="HOLIDAY"
            with pytest.raises(HTTPException):
                calendar_update(db,code,change,"ADMIN")
            db.execute(insert(adj).values(adjustment_code="ADJ1",assignment_code="EGA1",adjustment_type="DAY_SWAP",from_calendar_item_code=code,to_calendar_item_code=rows[1]["calendar_item_code"],created_by="ADMIN"))
            db.commit()
            current=CalendarCreate(**{**original.model_dump(),"day_type":"HOLIDAY"})
            # Structural dependencies must still block master changes; leave-only
            # calendar edits are covered by test_leave_workflow.
            with pytest.raises(HTTPException, match="Calendar date has dependent swap or OT adjustments"):
                calendar_update(db,code,CalendarUpdate(**original.model_dump(),expected=current),"ADMIN")
            assert db.scalar(select(c.c.day_type).where(c.c.calendar_item_code==code))=="HOLIDAY"
    finally:
        engine.dispose()
