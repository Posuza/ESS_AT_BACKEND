"""Scheduling service checks. Run: python3 tests/test_scheduling_workspace.py DATABASE_PATH.
Every test uses a temporary SQLite backup. No production database mutation.
"""
from datetime import date, timedelta
from pathlib import Path
from contextlib import closing
from uuid import uuid4
import sqlite3, sys, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from app.services import roster_sessions as roster
from app.services.scheduling.revisions import revise_day
from app.services.scheduling.roster_repository import now_day

SOURCE=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else None

class Tests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        file=Path(temp.name)/'test.db'
        with closing(sqlite3.connect(f'{SOURCE.as_uri()}?mode=ro',uri=True)) as src, closing(sqlite3.connect(file)) as dst:
            src.backup(dst)
        engine=create_engine(f'sqlite:///{file}');self.addCleanup(engine.dispose)
        self.db=Session(engine);self.addCleanup(self.db.close)
        self.db.execute(text('PRAGMA foreign_keys=ON'))
        self.day=(date.fromisoformat(now_day())+timedelta(days=100)).isoformat()
        self.emp=roster.one(self.db,"SELECT employee_code FROM employees WHERE is_active=1 AND (start_date IS NULL OR start_date<=:d) AND (leave_date IS NULL OR leave_date>=:d) AND length(employee_code)<=6 LIMIT 1",d=self.day)['employee_code']
        self.shift=roster.one(self.db,"SELECT shift_id FROM at_shifts WHERE is_active=1 AND mark_flag=0 AND effective_from<=:d AND (effective_to IS NULL OR effective_to>=:d) LIMIT 1",d=self.day)['shift_id']
        self.payload=dict(code='TEST-'+uuid4().hex[:12],name='Workspace test',start=self.day,end=self.day,target_scope='EMPLOYEE',target_id=self.emp,source_design_id=None,source_design_version=None,expected_version=None,is_active=True,members=[dict(employee_code=self.emp,effective_from=self.day,effective_to=self.day)],items=[self.item(None,1)],checkin_location_type='UNREGISTERED',checkin_location_id=None,checkout_location_type='UNREGISTERED',checkout_location_id=None)
        self.draft=roster.save(self.db,self.payload,self.emp); self.db.commit()
        self.id=self.draft['id']
    def item(self,emp,seq,kind='WORK',start='06:00:00',end='10:00:00'):
        work=kind=='WORK'
        return dict(work_date=self.day,employee_code=emp,shift_sequence=seq,day_type=kind,shift_id=self.shift if work else None,work_mode='ONSITE' if work else None,planned_start_time=start if work else None,planned_end_time=end if work else None,reason=None,checkin_location_type=None,checkin_location_id=None,checkout_location_type=None,checkout_location_id=None)
    def publish(self):
        result=roster.publish(self.db,self.id,self.draft['version'],self.emp);self.db.commit();return result
    def revise(self,items,version=None):
        return revise_day(self.db,self.id,dict(work_date=self.day,employee_code=self.emp,items=items,expected_version=version if version is not None else roster.get_roster(self.db,self.id)['version'],reason='Approved future change'),self.emp)
    def current(self):
        return roster.rows(self.db,'SELECT * FROM at_schedule_session WHERE schedule_id=:id AND is_current=1 ORDER BY shift_sequence',id=self.id)
    def denied(self,fn):
        with self.assertRaises(HTTPException):fn()
        self.db.rollback()
    def test_preview_read_only_and_publish(self):
        p=roster.preview(self.db,self.id,self.draft['version'],self.emp)
        self.assertEqual(p['counts'],{'WORK':1,'OFF':0,'HOLIDAY':0});self.assertEqual(self.current(),[])
        self.assertEqual(roster.get_roster(self.db,self.id)['version'],self.draft['version'])
        self.assertEqual(self.publish()['count'],1); self.assertEqual(len(self.current()),1)
    def test_conflicting_preview_and_publish(self):
        self.publish();self.payload['code']='OTHER-'+uuid4().hex[:8]; other=roster.save(self.db,self.payload,self.emp);self.db.commit()
        self.denied(lambda:roster.preview(self.db,other['id'],other['version'],self.emp))
        self.denied(lambda:roster.publish(self.db,other['id'],other['version'],self.emp))
        self.assertEqual(roster.get_roster(self.db,other['id'])['status'],'DRAFT')
    def test_revision_preserves_original_and_multiple_slots(self):
        self.publish();old=self.current()[0]; v=roster.get_roster(self.db,self.id)['version']
        r=self.revise([self.item(self.emp,1,start='07:00:00',end='11:00:00'),self.item(self.emp,2,start='14:00:00',end='18:00:00')]);self.db.commit()
        new=self.current();self.assertEqual(len(new),2);self.assertEqual(new[0]['supersedes_session_id'],old['session_id']);self.assertEqual(new[0]['session_version'],2)
        historical=roster.one(self.db,'SELECT * FROM at_schedule_session WHERE session_id=:id',id=old['session_id']);self.assertEqual(historical['planned_start_at'],old['planned_start_at']);self.assertEqual(historical['shift_rules_snapshot'],old['shift_rules_snapshot']);self.assertEqual(historical['is_current'],0)
        self.assertEqual(r['version'],v+1);self.denied(lambda:self.revise([self.item(self.emp,1,'OFF')],version=v))
        self.revise([self.item(self.emp,1,'OFF')]);self.db.commit();self.assertEqual([r['day_type'] for r in self.current()],['OFF'])
        self.assertEqual(roster.one(self.db,'SELECT count(*) AS n FROM at_schedule_session WHERE schedule_id=:id',id=self.id)['n'],4)
        self.assertEqual(self.db.execute(text('PRAGMA foreign_key_check')).all(),[])
    def test_revision_rejects_readiness_and_rolls_back(self):
        self.publish(); old=self.current()[0];v=roster.get_roster(self.db,self.id)['version']
        roster.insert(self.db,'at_work_readiness',dict(employee_code=self.emp,work_date=self.day,status='READY',created_by=self.emp,schedule_session_id=old['session_id']));self.db.commit()
        self.denied(lambda:self.revise([self.item(self.emp,1,'OFF')]));self.assertEqual(self.current()[0]['session_id'],old['session_id']);self.assertEqual(roster.get_roster(self.db,self.id)['version'],v)
    def test_revision_rejects_overlap_and_rolls_back(self):
        self.publish();old=self.current()[0];v=roster.get_roster(self.db,self.id)['version']
        self.denied(lambda:self.revise([self.item(self.emp,1,start='07:00:00',end='12:00:00'),self.item(self.emp,2,start='11:00:00',end='15:00:00')]))
        self.assertEqual(self.current()[0]['session_id'],old['session_id']);self.assertEqual(roster.get_roster(self.db,self.id)['version'],v)

if __name__=='__main__':
    if not SOURCE or not SOURCE.is_file(): raise SystemExit('Usage: python3 tests/test_scheduling_workspace.py DATABASE_PATH')
    unittest.main(argv=[sys.argv[0]],verbosity=2)
