"""Canonical punch lifecycle using only disposable databases."""
import json
import os
import pytest
from datetime import date, datetime
from sqlalchemy import create_engine, MetaData, Table, Column, String, Integer, Date, DateTime, Text, select, insert, update, inspect
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.core.table_registry import clear_table_registry
from app.services.attendance_persistence import sync_attendance_lifecycle

@pytest.mark.parametrize("url", ["sqlite+pysqlite:///:memory:"] + ([os.environ["ESS_TEST_MYSQL_URL"]] if os.environ.get("ESS_TEST_MYSQL_URL") else []))
def test_lifecycle(url):
    engine=create_engine(url)
    meta=MetaData()
    a=Table("at_employee_group_assignment",meta,Column("assignment_code",String(80),primary_key=True),Column("employee_code",String(20)),Column("is_used",Integer))
    s=Table("at_group_shift",meta,Column("group_shift_code",String(80),primary_key=True),Column("is_used",Integer))
    j=Table("at_emp_shift_adjustment",meta,Column("adjustment_code",String(80),primary_key=True),Column("assignment_code",String(80)),Column("adjustment_type",String(24)),Column("from_calendar_item_code",String(80)),Column("to_calendar_item_code",String(80)))
    r=Table("at_time_record",meta,Column("time_record_code",String(80),primary_key=True),Column("emp_shift_code",String(80)),Column("employee_code",String(20)),Column("work_date",Date),Column("checkin",String(32)),Column("checkout",String(32)),Column("is_active",Integer),Column("is_deleted",Integer))
    c=Table("at_time_checkout",meta,Column("time_checkout_code",String(80),primary_key=True),Column("time_record_code",String(80)),Column("is_active",Integer),Column("is_deleted",Integer))
    l=Table("at_time_record_log",meta,Column("time_record_log_code",String(80),primary_key=True),Column("time_record_code",String(80)),Column("action",String(20)),Column("changed_at",DateTime),Column("after_data",Text))
    created=False
    try:
        assert not set(inspect(engine).get_table_names()) & set(meta.tables), "Tests require empty disposable tables"
        meta.create_all(engine)
        created=True
        day=date(2027,1,4)
        snapshot=dict(emp_shift_code="GS-test",employee_code="TEST01",work_date=str(day),shift_type="WORK",assignment_code="EGA1",group_shift_code="GS1",adjustment_codes=["ADJ1"],planned_start_at="2027-01-04T22:00:00",planned_end_at="2027-01-05T06:00:00")
        with Session(engine) as db:
            db.execute(insert(a).values(assignment_code="EGA1",employee_code="TEST01",is_used=0))
            db.execute(insert(s).values(group_shift_code="GS1",is_used=0))
            db.execute(insert(j).values(adjustment_code="ADJ1",assignment_code="EGA1",adjustment_type="TIME_SWAP",from_calendar_item_code="CI1",to_calendar_item_code="CI2"))
            db.execute(insert(r).values(time_record_code="TR1",emp_shift_code="GS-test",employee_code="TEST01",work_date=day,checkin="2027-01-04 22:00:00",is_active=1,is_deleted=0))
            db.execute(insert(l).values(time_record_log_code="L1",time_record_code="TR1",action="CREATE",changed_at=datetime(2027,1,4,22),after_data=json.dumps(dict(source="PUNCH_SNAPSHOT",snapshot=snapshot))))
            db.commit()
            sync_attendance_lifecycle(db,"TR1")
            assert db.scalar(select(j.c.adjustment_code))=="ADJ1"
            assert all(db.scalar(select(t.c.is_used))==1 for t in (a,s))
            db.rollback()
            assert all(db.scalar(select(t.c.is_used))==0 for t in (a,s))
            sync_attendance_lifecycle(db,"TR1")
            db.commit()
            db.execute(update(r).values(checkout="2027-01-05 06:00:00"))
            db.execute(insert(c).values(time_checkout_code="TC1",time_record_code="TR1",is_active=1,is_deleted=0))
            sync_attendance_lifecycle(db,"TR1")
            db.commit()
            db.execute(update(r).values(is_active=0,is_deleted=1))
            sync_attendance_lifecycle(db,"TR1")
            assert tuple(db.execute(select(c.c.is_active,c.c.is_deleted)).one())==(0,1)
            db.rollback()
            assert tuple(db.execute(select(c.c.is_active,c.c.is_deleted)).one())==(1,0)
            db.execute(update(r).values(checkin=None))
            with pytest.raises(HTTPException): sync_attendance_lifecycle(db,"TR1")
            db.rollback()
            db.execute(update(r).values(employee_code="OTHER1"))
            with pytest.raises(HTTPException): sync_attendance_lifecycle(db,"TR1")
            db.rollback()
    finally:
        clear_table_registry(engine)
        # Only drop tables created in this isolated test; avoid touching existing tables.
        if created: meta.drop_all(engine)
        engine.dispose()
