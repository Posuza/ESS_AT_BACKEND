"""Resolve actual canonical rows and exercise adjustment writes on disposable SQLite/MySQL."""
import os
from datetime import date, datetime, time
from unittest.mock import patch
import pytest
from sqlalchemy import create_engine, MetaData, Table, Column, String, Date, DateTime, select, insert, inspect
from sqlalchemy.orm import Session
from app.models.group_scheduling import employee_group, group_shift, calendar_item, employee_group_assignment, emp_shift_adjustment
from app.models.attendance_tables import emp_shift_log
from app.core.code_sequences import install_mysql_lock_release
from app.core.table_registry import clear_table_registry
from app.schemas.group_scheduling import AdjustmentCreate
from app.services.scheduling.calendar_assignment import adjustment_create
from app.services.scheduling.schedule_resolver import resolve_schedule, shift_interval
from app.services.scheduling.attendance_schedule import group_plans
from app.services.attendance_window import build_recording_window
from fastapi import HTTPException

URLS=["sqlite+pysqlite:///:memory:"]+([os.environ["ESS_TEST_MYSQL_URL"]] if os.environ.get("ESS_TEST_MYSQL_URL") else [])
CASES=[
 ("B-D-2/3","18:00","03:00","22:30","03:00",0),
 ("B-N-3/3","21:00","06:00","01:30","06:00",1),
 ("E-N-2/2","20:00","05:00","00:00","05:00",1),
 ("F-D-2/3","15:30","00:00","19:30","00:00",0),
 ("F-N-3/3","23:30","08:00","03:30","08:00",1),
]

@pytest.mark.parametrize("url", URLS)
def test_overnight_schedules_and_adjustments(url):
    engine=create_engine(url)
    install_mysql_lock_release(engine)
    md=MetaData()
    g,s,c,a,j,h=[t.to_metadata(md) for t in (employee_group,group_shift,calendar_item,employee_group_assignment,emp_shift_adjustment,emp_shift_log)]
    for name in ("at_time_record","at_work_readiness"):
        columns = [Column("code",String(80),primary_key=True),Column("employee_code",String(20)),Column("work_date",Date)]
        if name == "at_time_record":
            columns.append(Column("checkout",DateTime))
        Table(name,md,*columns)
    created=False
    try:
        assert not set(inspect(engine).get_table_names()) & set(md.tables), "Tests require empty disposable tables"
        md.create_all(engine)
        created=True
        day=date(2027,1,4)
        with Session(engine) as db:
            db.execute(insert(g).values(employee_group_code="WC1",employee_group_name="Night",created_by="ADMIN"))
            for i,(family,full_in,full_out,half_in,half_out,offset) in enumerate(CASES):
                for period,start,end in (("FULL",full_in,full_out),("HALF_SECOND",half_in,half_out)):
                    db.execute(insert(s).values(group_shift_code=family+"-"+period.replace("_","-")+"-V1",version="V1",work_period=period,duration_type=48,shift_name=family,plan_check_in=time.fromisoformat(start),plan_check_out=time.fromisoformat(end),ot_type="NONE",effective_at=datetime(2027,1,1),created_by="ADMIN"))
            db.execute(insert(a).values(assignment_code="EGA1",employee_code="TEST01",version="V1",employee_group_code="WC1",effective_at=datetime(2027,1,1),created_by="ADMIN"))
            db.execute(insert(c).values(calendar_item_code="CI1",work_date=day,employee_group_code="WC1",day_type="WORK_HALF_SECOND",group_shift_code="B-N-3/3-HALF-SECOND-V1"))
            db.commit()
            for family,_,_,half_in,half_out,offset in CASES:
                row=db.execute(select(s).where(s.c.group_shift_code==family+"-HALF-SECOND-V1")).mappings().one()
                start,end=shift_interval(db,row,day)
                assert (start.date()-day).days==offset
                assert start.time()==time.fromisoformat(half_in)
                assert end.date()==date(2027,1,5) and end.time()==time.fromisoformat(half_out)
            resolved=resolve_schedule(db,"TEST01",day)
            assert resolved["work_periods"]==[dict(start_at="2027-01-05T01:30:00",end_at="2027-01-05T06:00:00")]
            plan=group_plans(resolved,"TEST01",day)[0]
            window=build_recording_window(db,plan)
            assert window.checkin_open==datetime(2027,1,4,22,30)
            assert window.checkout_close.date()==date(2027,1,5)
            with patch("app.services.scheduling.calendar_assignment.now",return_value=datetime(2027,1,1)):
                adjustment_create(db,AdjustmentCreate(assignment_code="EGA1",adjustment_type="LEAVE",from_calendar_item_code="CI1",from_start_at="2027-01-05T01:30",from_end_at="2027-01-05T02:30",reason="Test overnight leave"),"ADMIN")
            adjusted = resolve_schedule(db,"TEST01",day)
            assert adjusted["work_periods"]==[dict(start_at="2027-01-05T02:30:00",end_at="2027-01-05T06:00:00")]
            assert adjusted["attendance_work_periods"]==resolved["work_periods"]
            adjusted_plan=group_plans(adjusted,"TEST01",day)[0]
            adjusted_window=build_recording_window(db,adjusted_plan)
            assert adjusted_window.checkin_open==window.checkin_open
            assert adjusted_window.checkout_close==window.checkout_close
            assert db.scalar(select(h.c.action))=="ADJUSTMENT_CREATE"
            with pytest.raises(HTTPException):
                shift_interval(db,dict(row,group_shift_code="MISSING-HALF-SECOND-V1"),day)
    finally:
        clear_table_registry(engine)
        if created: md.drop_all(engine)
        engine.dispose()
