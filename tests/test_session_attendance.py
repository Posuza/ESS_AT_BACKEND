"""Isolated service integration checks on a temporary copy of the supplied DB.
Run from backend: python3 tests/test_session_attendance.py ../database/guts_ess_dev.db
No application startup, authentication or network calls are performed.
"""
from datetime import datetime, date, timedelta
from pathlib import Path
import json, sqlite3, sys, tempfile, unittest
from unittest.mock import patch
from contextlib import closing
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from sqlalchemy import create_engine,text,select
from sqlalchemy.orm import Session
from app.services.attendance_schedule import published_plans
from app.services.attendance_window import build_plan_window
from app.services.session_attendance import selected_plan,punch_plan,record_plan
from app.services.time_record import TimeRecordService
from app.services.time_checkout import TimeCheckoutService
from app.services.work_readiness import set_readiness,is_ready_for_work_date
from app.services.image_storage import ImageStorageService
from app.schemas.time_record import TimeRecordCheckIn,TimeRecordCheckOut
from app.models.time_record import TimeRecord
from app.models.time_checkout import TimeCheckout

SOURCE=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else None
# valid 1px PNG evidence fixture, written only into temporary uploads
PHOTO='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.file=Path(self.tmp.name)/'test.db'
        with closing(sqlite3.connect(f'{SOURCE.as_uri()}?mode=ro',uri=True)) as src, closing(sqlite3.connect(self.file)) as dst: src.backup(dst)
        self.engine=create_engine(f'sqlite:///{self.file}'); self.addCleanup(self.engine.dispose)
        self.db=Session(self.engine,expire_on_commit=False); self.addCleanup(self.db.close)
        self.day=date(2031,1,15)
        row=dict(self.db.execute(text("SELECT * FROM at_schedule_session WHERE day_type='WORK' AND checkin_location_type='REGISTERED' AND checkout_location_type='REGISTERED' LIMIT 1")).mappings().one() )
        self.emp=row['employee_code']; self.day=date(2031,1,15)
        self.sids=[]
        self.loc=json.loads(row['location_rules_snapshot']); self.lat=self.loc['checkin']['latitude'];self.lng=self.loc['checkin']['longitude']
        # Use another registered site if available. The test exercises independent in/out rules even if only one site exists.
        site=self.db.execute(text("SELECT location_id,location_name,latitude,longitude,radius_meter,grace_meter FROM at_site_location WHERE location_id<>:id AND is_active=1 AND latitude IS NOT NULL AND longitude IS NOT NULL LIMIT 1"),{'id':self.loc['checkin']['id']}).mappings().first()
        if site:
            self.loc['checkout']={'type':'REGISTERED','id':site['location_id'],'name':site['location_name'],'latitude':site['latitude'],'longitude':site['longitude'],'radius_meter':site['radius_meter'],'grace_meter':site['grace_meter']}
        rules=json.loads(row['shift_rules_snapshot']);rules.update(checkin_open_before_minutes=30,checkin_open_after_minutes=30,checkout_open_before_minutes=30,checkout_open_after_minutes=30)
        row.pop('session_id');row.update(work_date=self.day.isoformat(),session_version=1,supersedes_session_id=None,is_current=1,session_status='PUBLISHED',shift_rules_snapshot=json.dumps(rules),location_rules_snapshot=json.dumps(self.loc),checkout_location_id=self.loc['checkout']['id'],checkout_location_name=self.loc['checkout']['name'])
        for seq,start,end in [(1,'06:00','10:00'),(2,'14:00','18:00')]:
            row.update(shift_sequence=seq,planned_start_at=f'{self.day} {start}:00',planned_end_at=f'{self.day} {end}:00')
            result=self.db.execute(text(f"INSERT INTO at_schedule_session ({','.join(row)}) VALUES ({','.join(':'+k for k in row)})"),row)
            self.sids.append(result.lastrowid)
        self.db.commit()
        self.addCleanup(patch.stopall)
        patch.object(ImageStorageService,'UPLOAD_ROOT',Path(self.tmp.name)/'uploads').start()
    def dt(self,h): return datetime.combine(self.day,datetime.strptime(h,'%H:%M').time())
    def ready(self,sid,h): return set_readiness(self.db,self.emp,work_date=self.day,session_id=sid,now=self.dt(h))
    def checkin(self,sid,h):
        with patch('app.services.time_record.now_local',return_value=self.dt(h)):
            return TimeRecordService.create_time_record(self.db,TimeRecordCheckIn(employee_code=self.emp,work_date=self.day,schedule_session_id=sid,checkin=str(self.dt(h)),current_latitude=self.lat,current_longitude=self.lng,created_by=self.emp,images_checkin_1=PHOTO))
    def assert_denied(self,fn):
        with self.assertRaises(HTTPException):fn()
        self.db.rollback()
    def test_readiness_and_two_checkins(self):
        a,b=self.sids;self.ready(a,'06:00')
        self.assertTrue(is_ready_for_work_date(self.db,self.emp,self.day,session_id=a));self.assertFalse(is_ready_for_work_date(self.db,self.emp,self.day,session_id=b))
        r1=self.checkin(a,'06:00');self.assert_denied(lambda:self.checkin(a,'06:00'))
        self.assert_denied(lambda:self.checkin(b,'14:00'));self.ready(b,'14:00');r2=self.checkin(b,'14:00')
        self.assertNotEqual(r1.time_record_id,r2.time_record_id);self.assertEqual(r2.schedule_session_id,b)
    def test_snapshot_and_ownership(self):
        a=self.sids[0];p=punch_plan(self.db,self.emp,self.day,a)
        self.assertEqual(build_plan_window(self.db,p).start,self.dt('06:00'))
        self.assert_denied(lambda:punch_plan(self.db,self.emp,self.day,None));self.assert_denied(lambda:punch_plan(self.db,'ZZZZZZ',self.day,a))
        self.assert_denied(lambda:TimeRecordService._validate_plan_location(self.db,p,'checkin',0,0))
        self.db.execute(text('UPDATE at_shifts SET start_time=\'23:59:00\',is_active=0 WHERE shift_id=:id'),{'id':p.shift_id});self.db.execute(text('UPDATE at_site_location SET latitude=0,longitude=0 WHERE location_id=:id'),{'id':p.checkin_location_id});self.db.commit()
        self.ready(a,'06:00');r=self.checkin(a,'06:00');self.assertEqual(r.planned_start_at,self.dt('06:00'));self.assertEqual(r.checkin_location_id,p.checkin_location_id)
    def test_exact_checkout_even_when_newer_record_exists(self):
        a,b=self.sids;self.ready(a,'06:00');r1=self.checkin(a,'06:00');self.ready(b,'14:00');r2=self.checkin(b,'14:00')
        # Exercise historical version lookup after the original session has been retired.
        self.db.execute(text('UPDATE at_schedule_session SET is_current=0 WHERE session_id=:id'),{'id':a});self.db.commit()
        self.assertEqual(record_plan(self.db,r1).schedule_session_id,a)
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None): return datetime.combine(date(2031,1,15),datetime.strptime('10:00','%H:%M').time(),tzinfo=tz)
        loc=self.loc['checkout'];request=str(uuid4())
        payload=TimeRecordCheckOut(updated_by=self.emp,checkout=str(self.dt('10:00')),current_latitude=loc['latitude'],current_longitude=loc['longitude'],images_checkout_1=PHOTO,request_id=request)
        with patch('app.services.time_record.now_local',return_value=self.dt('10:00')), patch('app.services.time_checkout.datetime',Clock):
            out=TimeCheckoutService.append_checkout(self.db,r1,payload);TimeCheckoutService.append_checkout(self.db,r1,payload)
        self.assertEqual(out.checkout_location_id,loc['id']);self.assertIsNone(r2.checkout)
        self.assertEqual(len(self.db.scalars(select(TimeCheckout).where(TimeCheckout.time_record_id==r1.time_record_id)).all()),1)
    def test_overnight_window(self):
        a=self.sids[0]; self.db.execute(text('UPDATE at_schedule_session SET planned_start_at=:s,planned_end_at=:e WHERE session_id=:id'),{'id':a,'s':str(self.dt('22:00')),'e':str(self.dt('05:00')+timedelta(days=1))});self.db.commit()
        p=selected_plan(self.db,self.emp,self.day,a);w=build_plan_window(self.db,p);self.assertEqual(w.end.date(),self.day+timedelta(days=1));self.assertEqual(w.checkout_open,w.end-timedelta(minutes=30))
        self.ready(a,'22:00');self.assertEqual(self.checkin(a,'22:00').work_date,self.day)

if __name__=='__main__':
    if not SOURCE or not SOURCE.is_file():raise SystemExit('Usage: python tests/test_session_attendance.py DATABASE_PATH')
    unittest.main(argv=[sys.argv[0]],verbosity=2)
