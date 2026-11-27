"""Integration tests on a disposable copy of the migrated ESS SQLite database.
Run: python tests/test_roster_sessions.py /path/to/migrated.db
"""
import copy, importlib.util, sqlite3, sys, tempfile, unittest
from datetime import date, timedelta
from contextlib import closing
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from fastapi import HTTPException
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
spec_r=importlib.util.spec_from_file_location('roster_sessions',ROOT/'app/services/roster_sessions.py'); r=importlib.util.module_from_spec(spec_r);spec_r.loader.exec_module(r)
spec=importlib.util.spec_from_file_location('migration',ROOT/'migrations/migrate_roster_sessions.py'); migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
SOURCE=Path(sys.argv.pop(1)).resolve(strict=True)
class RosterTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'test.db'
        with closing(sqlite3.connect(SOURCE)) as src,closing(sqlite3.connect(self.path)) as dst: src.backup(dst)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('PRAGMA foreign_keys=ON');migration.migrate(db);migration.migrate(db)
        self.engine=create_engine('sqlite:///'+str(self.path));self.db=Session(self.engine)
        self.db.execute(text('PRAGMA foreign_keys=ON'))
        self.day=(date.fromisoformat(r.now_day())+timedelta(days=2)).isoformat();self.next=(date.fromisoformat(self.day)+timedelta(days=1)).isoformat()
        e=r.rows(self.db,'SELECT employee_code FROM employees WHERE is_active=1 AND department_id=7 AND leave_date IS NULL LIMIT 2');self.emps=[x['employee_code'] for x in e]
        self.actor=self.emps[0]
        self.counts={t:r.one(self.db,'SELECT count(*) AS n FROM '+t)['n'] for t in ('at_time_record','at_time_checkout','at_work_readiness','at_schedule_assignment')}
        self.p={'code':'ROSTER-TEST','name':'Roster test','start':self.day,'end':self.next,'target_scope':'DEPARTMENT','target_id':'7','members':[{'employee_code':e,'effective_from':self.day,'effective_to':self.next} for e in self.emps], 'items':[self.slot(self.day,103),self.slot(self.day,104,seq=2),self.slot(self.next,101),self.slot(self.next,None,emp=self.emps[0],kind='OFF')], 'checkin_location_type':'REGISTERED','checkin_location_id':901,'checkout_location_type':'REGISTERED','checkout_location_id':902}
    def slot(self,d,shift,seq=1,emp=None,kind='WORK',**kw):
        return dict(work_date=d,employee_code=emp,shift_sequence=seq,day_type=kind,shift_id=shift,work_mode='ONSITE' if shift else None,planned_start_time=None,planned_end_time=None,reason=None,checkin_location_type=None,checkin_location_id=None,checkout_location_type=None,checkout_location_id=None)|kw
    def tearDown(self): self.db.close();self.engine.dispose();self.tmp.cleanup()
    def save(self,p=None):
        result=r.save(self.db,p or self.p,self.actor);self.db.commit();return result
    def pub(self,p):
        result=r.publish(self.db,p['id'],p['version'],self.actor);self.db.commit();return result
    def test_publication_idempotence_and_history(self):
        p=self.save(); result=self.pub(p);self.assertEqual(result['count'],6);self.assertEqual(self.pub(p)['count'],6)
        rows=r.rows(self.db,'SELECT * FROM at_schedule_session WHERE schedule_id=:id ORDER BY employee_code,work_date,shift_sequence',id=p['id']);self.assertEqual(len(rows),6);self.assertTrue(any(x['day_type']=='OFF' and x['planned_start_at'] is None for x in rows));self.assertTrue(all(x['checkin_location_id']==901 and x['checkout_location_id']==902 for x in rows if x['day_type']=='WORK'))
        first=rows[0];self.db.execute(text("UPDATE at_shifts SET shift_name='renamed' WHERE shift_id=103"));self.assertEqual(r.one(self.db,'SELECT shift_name FROM at_schedule_session WHERE session_id=:id',id=first['session_id'])['shift_name'],first['shift_name'])
        for t,n in self.counts.items(): self.assertEqual(r.one(self.db,'SELECT count(*) AS n FROM '+t)['n'],n)
        with self.assertRaises(HTTPException): r.save(self.db,self.p|{'expected_version':p['version']+1},self.actor,p['id'])
    def test_cross_roster_conflict(self):
        p=self.save();self.pub(p);q=self.save(self.p|{'code':'OTHER-TEST'})
        with self.assertRaises(HTTPException): r.publish(self.db,q['id'],q['version'],self.actor)
        self.db.rollback();self.assertEqual(r.get_roster(self.db,q['id'])['status'],'DRAFT')
    def test_overnight_overlap(self):
        p=copy.deepcopy(self.p);p['items']=[self.slot(self.day,102),self.slot(self.next,103,planned_start_time='04:00:00')]
        with self.assertRaises(HTTPException): r.save(self.db,p,self.actor)
        self.db.rollback();self.assertIsNone(r.one(self.db,"SELECT schedule_id FROM at_schedule WHERE schedule_code='ROSTER-TEST'"))
    def test_individual_locations_and_time(self):
        p=copy.deepcopy(self.p);p['items'].append(self.slot(self.day,103,emp=self.emps[0],planned_start_time='09:00:00',checkin_location_type='REGISTERED',checkin_location_id=903,checkout_location_type='UNREGISTERED'))
        result=self.save(p);self.pub(result);a=r.one(self.db,'SELECT * FROM at_schedule_session WHERE employee_code=:e AND work_date=:d',e=self.emps[0],d=self.day);self.assertEqual(a['checkin_location_id'],903);self.assertEqual(a['checkout_location_type'],'UNREGISTERED');self.assertTrue(a['planned_start_at'].endswith('09:00:00'))
    def test_member_date_and_draft_revision(self):
        p=copy.deepcopy(self.p);p['members'][1]['effective_from']=self.next;original=self.save(p);p['name']='Renamed draft';p['expected_version']=original['version'];revised=r.save(self.db,p,self.actor,original['id']);self.db.commit();self.assertEqual(revised['version'],original['version']+1);self.assertEqual(self.pub(revised)['count'],4)
if __name__=='__main__': unittest.main(verbosity=2)
