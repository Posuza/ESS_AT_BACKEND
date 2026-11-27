"""Read-only compatibility check before installing session attendance code."""
import argparse, sqlite3, json
from pathlib import Path
from contextlib import closing

def check(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        required={'at_schedule_session':{'session_id','employee_code','work_date','shift_sequence','shift_rules_snapshot','location_rules_snapshot','is_current','session_status','planned_start_at','planned_end_at'},'at_time_record':{'schedule_session_id','time_record_id','employee_code','work_date'},'at_work_readiness':{'schedule_session_id','readiness_id'},'at_time_checkout':{'time_record_id','request_id'}}
        for table,columns in required.items():
            actual={r[1] for r in db.execute(f'PRAGMA table_info({table})')}
            if columns-actual: raise SystemExit(f'{table}: missing {sorted(columns-actual)}; apply roster schema migration first')
        unique=False
        for idx in db.execute('PRAGMA index_list(at_time_record)'):
            if idx['unique'] and [r['name'] for r in db.execute('PRAGMA index_info('+repr(idx['name'])+')')]==['schedule_session_id']:
                unique=True
        if not unique: raise SystemExit('Missing unique at_time_record(schedule_session_id) index. Apply roster schema migration first.')
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise SystemExit('Database integrity check failed')
        if db.execute('PRAGMA foreign_key_check').fetchone():raise SystemExit('Database foreign key check failed')
        for table in ('at_time_record','at_work_readiness'):
            bad=db.execute(f'''SELECT COUNT(*) FROM {table} r LEFT JOIN at_schedule_session s ON s.session_id=r.schedule_session_id WHERE r.schedule_session_id IS NOT NULL AND (s.session_id IS NULL OR s.employee_code<>r.employee_code OR s.work_date<>r.work_date)''').fetchone()[0]
            if bad:raise SystemExit(f'{table}: {bad} mismatched session references')
        rows=db.execute('''SELECT r.time_record_id,r.work_date,r.shift_id,r.checkin IS NOT NULL AND r.checkout IS NULL AS is_open,COUNT(s.session_id) AS candidates FROM at_time_record r JOIN at_schedule_session s ON s.employee_code=r.employee_code AND s.work_date=r.work_date AND s.day_type='WORK' AND s.is_current=1 AND s.session_status='PUBLISHED' WHERE r.schedule_session_id IS NULL AND NOT EXISTS(SELECT 1 FROM at_assignment a WHERE a.time_record_id=r.time_record_id) GROUP BY r.time_record_id ORDER BY r.time_record_id''').fetchall()
        print(json.dumps({'status':'schema ready','published_sessions':db.execute('SELECT count(*) FROM at_schedule_session').fetchone()[0],'legacy_records_needing_review':[dict(r) for r in rows]},indent=2))
        print('READ ONLY: no records linked, changed or deleted. Review open legacy records before enabling published attendance.')
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('database',type=Path);a=parser.parse_args();check(a.database)
