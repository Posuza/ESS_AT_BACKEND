"""Read-only preflight for the code-PK SQLite candidate. Run from backend."""
import argparse
import sqlite3
from pathlib import Path
import sys

KEYS = {'at_shift':'shift_code','at_shift_template':'shift_template_code','at_schedule':'schedule_code','at_schedule_template':'schedule_template_code','at_schedule_template_item':'schedule_template_item_code','at_schedule_item':'schedule_item_code','at_schedule_member':'schedule_member_code','at_schedule_day':'day_code','at_schedule_day_item':'day_item_code','at_schedule_day_log':'day_log_code','at_schedule_day_item_log':'day_item_log_code','at_time_record':'time_record_code','at_time_checkout':'time_checkout_code','at_work_readiness':'readiness_code','at_assignment':'assignment_code','at_assignment_change_log':'assignment_change_code'}

def main():
    p=argparse.ArgumentParser();p.add_argument('--db',required=True);a=p.parse_args()
    path=Path(a.db).resolve(strict=True)
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as c:
        for table,key in KEYS.items():
            cols=c.execute(f'PRAGMA table_info("{table}")').fetchall()
            assert [r[1] for r in cols if r[5]]==[key],f'Wrong PK: {table}'
            assert next(r[2] for r in cols if r[1]==key).upper().startswith(('TEXT','VARCHAR','CHAR','STRING')),f'Wrong PK type: {table}'
            print(table,key,c.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])
        tables=[r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        assert all(not c.execute(f'PRAGMA foreign_key_list("{t}")').fetchall() for t in tables),'Foreign keys remain'
        assert c.execute('PRAGMA integrity_check').fetchall()==[('ok',)],'SQLite integrity failed'
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.core.reference_validation import validate_references
    engine=create_engine('sqlite:///file:'+str(path)+'?mode=ro&uri=true')
    with Session(engine) as session:validate_references(session)
    engine.dispose()
    print('Code-PK schema and backend reference checks OK')
if __name__=='__main__':main()
