from datetime import date
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, MetaData, Table, Column, String, Date, insert
from sqlalchemy.orm import Session
from app.services.scheduling.calendar_assignment import ensure_schedule_unused

@pytest.mark.parametrize("history_table", ["at_time_record","at_work_readiness"])
def test_schedule_history_protects_affected_dates(history_table):
    engine=create_engine("sqlite://")
    meta=MetaData()
    tables={name:Table(name,meta,Column("employee_code",String(20)),Column("work_date",Date))
            for name in ("at_time_record","at_work_readiness")}
    try:
        meta.create_all(engine)
        with Session(engine) as db:
            day=date(2027,1,5)
            db.execute(insert(tables[history_table]).values(employee_code="E1",work_date=day))
            ensure_schedule_unused(db,"E2",days={day})
            ensure_schedule_unused(db,"E1",days={date(2027,1,6)})
            ensure_schedule_unused(db,"E1",from_date=date(2027,1,6))
            for scope in (dict(days={day}),dict(from_date=date(2027,1,4))):
                with pytest.raises(HTTPException) as error:
                    ensure_schedule_unused(db,"E1",**scope)
                assert error.value.status_code==409
    finally:
        engine.dispose()
