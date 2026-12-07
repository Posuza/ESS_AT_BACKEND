import unittest
from datetime import datetime
from unittest.mock import patch
from sqlalchemy import create_engine, MetaData, Table, Column, String, DateTime, Date
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.api.endpoints.scheduling import emp_shifts as m

class ShiftOverlapTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine("sqlite://")
        md=MetaData()
        self.t=Table("at_emp_shift",md,Column("emp_shift_code",String,primary_key=True),Column("employee_code",String),Column("work_date",Date),Column("status",String),Column("shift_type",String),Column("planned_start_at",DateTime),Column("planned_end_at",DateTime),Column("overtime_mode",String),Column("overtime_start_at",DateTime),Column("overtime_end_at",DateTime))
        md.create_all(self.engine)
        self.db=Session(self.engine)
        self.p=patch.object(m,"table",return_value=self.t)
        self.p.start()
        self.addCleanup(self.p.stop)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
    def row(self,code,start,end,employee="E1",status="ACTIVE"):
        a,b=datetime.fromisoformat(start),datetime.fromisoformat(end)
        return dict(emp_shift_code=code,employee_code=employee,work_date=a.date(),status=status,shift_type="WORK",planned_start_at=a,planned_end_at=b,overtime_mode="NONE",overtime_start_at=None,overtime_end_at=None)
    def reject(self,row,exclude=None):
        with self.assertRaises(HTTPException) as ctx:
            m.guard_work_overlap(self.db,row,exclude)
        self.assertEqual(ctx.exception.status_code,409)
    def test_create_edit_adjacent_days(self):
        night=self.row("N","2027-01-01T20:00","2027-01-02T08:00")
        self.db.execute(self.t.insert(),night)
        early=self.row("E","2027-01-02T06:00","2027-01-02T14:00")
        self.reject(early)
        m.guard_work_overlap(self.db,self.row("A","2027-01-02T08:00","2027-01-02T17:00"))
        m.guard_work_overlap(self.db,night,"N")
        self.db.execute(self.t.insert(),self.row("A","2027-01-02T09:00","2027-01-02T17:00"))
        self.reject(early,"A")
        self.reject(self.row("N","2027-01-01T20:00","2027-01-02T10:00"),"N")
        m.guard_work_overlap(self.db,self.row("X","2027-01-02T06:00","2027-01-02T14:00","E2"))
    def test_same_day_and_cancelled(self):
        self.db.execute(self.t.insert(),self.row("A","2027-01-01T08:00","2027-01-01T12:00"))
        self.db.execute(self.t.insert(),self.row("C","2027-01-01T13:00","2027-01-01T17:00",status="CANCELLED"))
        self.reject(self.row("B","2027-01-01T11:00","2027-01-01T15:00"))
        m.guard_work_overlap(self.db,self.row("B","2027-01-01T12:00","2027-01-01T17:00"))
