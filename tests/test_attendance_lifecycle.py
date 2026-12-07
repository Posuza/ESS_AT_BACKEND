"""Exercise attendance lifecycle on disposable databases, without employee data."""
import os
import unittest
from datetime import date, datetime
from sqlalchemy import create_engine, MetaData, Table, Column, String, Integer, Date, DateTime, select, insert, update
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.core.table_registry import clear_table_registry
from app.services.attendance_persistence import sync_attendance_lifecycle

class LifecycleTests(unittest.TestCase):
    def test_lifecycle(self):
        urls=['sqlite+pysqlite:///:memory:']
        if os.environ.get('ESS_TEST_MYSQL_URL'):
            urls.append(os.environ['ESS_TEST_MYSQL_URL'])
        for url in urls:
            with self.subTest(dialect=url.split(':')[0]):
                engine=create_engine(url)
                meta=MetaData()
                # Dedicated, empty CI database only; never run on the live attendance schema.
                from sqlalchemy import inspect
                if set(inspect(engine).get_table_names()) & {'at_emp_shift','at_time_record','at_time_checkout'}:
                    engine.dispose()
                    self.fail('Lifecycle tests require an empty disposable attendance database')
                s=Table('at_emp_shift',meta,Column('emp_shift_code',String(80),primary_key=True),Column('employee_code',String(6)),Column('work_date',Date),Column('shift_type',String(10)),Column('status',String(10)),Column('checkin_used_at',DateTime),Column('checkout_used_at',DateTime))
                r=Table('at_time_record',meta,Column('time_record_code',String(80),primary_key=True),Column('emp_shift_code',String(80)),Column('employee_code',String(6)),Column('work_date',Date),Column('checkin',String(20)),Column('checkout',String(20)),Column('is_active',Integer),Column('is_deleted',Integer))
                c=Table('at_time_checkout',meta,Column('time_checkout_code',String(80),primary_key=True),Column('time_record_code',String(80)),Column('is_active',Integer),Column('is_deleted',Integer))
                try:
                    meta.create_all(engine)
                    day=date(2026,12,7)
                    with Session(engine) as db:
                        db.execute(insert(s).values(emp_shift_code='shift-test',employee_code='TEST01',work_date=day,shift_type='WORK',status='ACTIVE'))
                        db.execute(insert(r).values(time_record_code='record-test',emp_shift_code='shift-test',employee_code='TEST01',work_date=day,checkin='2026-12-07 22:00:00',is_active=1,is_deleted=0))
                        sync_attendance_lifecycle(db,'record-test')
                        self.assertEqual(db.scalar(select(s.c.checkin_used_at)),datetime(2026,12,7,22))
                        self.assertIsNone(db.scalar(select(s.c.checkout_used_at)))
                        db.commit()
                        db.execute(update(r).values(checkout='06:00:00'))
                        db.execute(insert(c).values(time_checkout_code='checkout-test',time_record_code='record-test',is_active=1,is_deleted=0))
                        sync_attendance_lifecycle(db,'record-test')
                        self.assertEqual(db.scalar(select(s.c.checkout_used_at)),datetime(2026,12,8,6))
                        db.commit()
                        db.execute(update(r).values(is_active=0,is_deleted=1))
                        sync_attendance_lifecycle(db,'record-test')
                        self.assertEqual(db.execute(select(c.c.is_active,c.c.is_deleted)).one(),(0,1))
                        db.rollback()
                        self.assertEqual(db.execute(select(c.c.is_active,c.c.is_deleted)).one(),(1,0))
                        db.execute(update(r).values(checkin=None))
                        with self.assertRaises(HTTPException):
                            sync_attendance_lifecycle(db,'record-test')
                        db.rollback()
                        db.execute(update(r).values(employee_code='OTHER1'))
                        with self.assertRaises(HTTPException):
                            sync_attendance_lifecycle(db,'record-test')
                        db.rollback()
                finally:
                    clear_table_registry(engine)
                    meta.drop_all(engine)
                    engine.dispose()

if __name__=='__main__':
    unittest.main()
