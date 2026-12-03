"""SQLite migration: reusable templates and versioned employee schedule days.
Run from backend: python3 scripts/migrate_schedule_days.py --db ../database/guts_ess_dev.db
Add --apply to migrate. Stop backend/workers before applying.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

RENAMES = {
    'at_shift_templates': 'at_shift_template',
    'at_schedule_design': 'at_schedule_template',
    'at_schedule_design_item': 'at_schedule_template_item',
    'at_schedule_session': 'at_schedule_day_item',
}
WINDOW_KEYS = ('checkin_open_at', 'checkin_close_at', 'checkout_open_at', 'checkout_close_at')


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def windows(row):
    if row['day_type'] != 'WORK':
        return dict.fromkeys(WINDOW_KEYS)
    rules = json.loads(row['shift_rules_snapshot'])
    start, end = (datetime.fromisoformat(row[k]) for k in ('planned_start_at', 'planned_end_at'))
    a, b, c, d = (int(rules[k]) for k in ('checkin_open_before_minutes', 'checkin_open_after_minutes', 'checkout_open_before_minutes', 'checkout_open_after_minutes'))
    if min(a,b,c,d) < 0 or end <= start:
        raise ValueError(f"Invalid frozen time rules for session {row['session_id']}")
    return dict(zip(WINDOW_KEYS, (x.isoformat(' ') for x in (start-timedelta(minutes=a),start+timedelta(minutes=b),end-timedelta(minutes=c),end+timedelta(minutes=d)))))


def table_names(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def count(db, name):
    return db.execute(f'SELECT count(*) FROM {name}').fetchone()[0]


def migrate(db):
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA legacy_alter_table=OFF')
    db.execute('BEGIN IMMEDIATE')
    try:
        names = table_names(db)
        new = set(RENAMES.values()) | {'at_schedule_day','at_schedule_day_log','at_schedule_day_item_log'}
        if new <= names and not (set(RENAMES) & names):
            if db.execute('PRAGMA foreign_key_check').fetchone():
                raise RuntimeError('Existing foreign-key violations')
            db.rollback()
            return {'already_migrated': True, **{n:count(db,n) for n in sorted(new)}}
        if not set(RENAMES) <= names or new & names:
            raise RuntimeError('Unexpected or partial schema; no migration applied')
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise RuntimeError('Pre-existing foreign-key violations; inspect before migration')
        old_counts = {n:count(db,n) for n in RENAMES}
        old_items = [dict(r) for r in db.execute('SELECT * FROM at_schedule_session ORDER BY session_id')]
        # Preserve every attendance/readiness record, not only linked rows.
        refs = {t:[tuple(r) for r in db.execute(f'SELECT * FROM {t} ORDER BY rowid')] for t in ('at_time_record','at_work_readiness')}
        for old, new_name in RENAMES.items():
            db.execute(f'ALTER TABLE {old} RENAME TO {new_name}')
        db.execute('''CREATE TABLE at_schedule_day (
            schedule_day_id INTEGER PRIMARY KEY, employee_code VARCHAR(20) NOT NULL REFERENCES employees(employee_code),
            work_date DATE NOT NULL, day_type TEXT NOT NULL CHECK(day_type IN ('WORK','OFF','HOLIDAY')),
            status TEXT NOT NULL CHECK(status IN ('PUBLISHED','CANCELLED')),
            version INTEGER NOT NULL DEFAULT 1 CHECK(version>0),
            created_by VARCHAR(20) NOT NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_by VARCHAR(20) NOT NULL, updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(employee_code, work_date))''')
        db.execute('ALTER TABLE at_schedule_day_item ADD COLUMN schedule_day_id INTEGER REFERENCES at_schedule_day(schedule_day_id)')
        db.execute('ALTER TABLE at_schedule_day_item ADD COLUMN reason_snapshot TEXT')
        for k in WINDOW_KEYS:
            db.execute(f'ALTER TABLE at_schedule_day_item ADD COLUMN {k} DATETIME')
        db.execute('CREATE INDEX ix_at_day_item_day ON at_schedule_day_item(schedule_day_id,is_current,shift_sequence)')
        db.execute('''CREATE TABLE at_schedule_day_log (
            log_id INTEGER PRIMARY KEY, schedule_day_id INTEGER NOT NULL REFERENCES at_schedule_day(schedule_day_id),
            action TEXT NOT NULL, old_version INTEGER, new_version INTEGER NOT NULL,
            before_data TEXT, after_data TEXT NOT NULL,
            change_reason TEXT NOT NULL, changed_by VARCHAR(20), changed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        db.execute('''CREATE TABLE at_schedule_day_item_log (
            log_id INTEGER PRIMARY KEY, schedule_day_id INTEGER NOT NULL REFERENCES at_schedule_day(schedule_day_id),
            session_id INTEGER NOT NULL REFERENCES at_schedule_day_item(session_id),
            previous_session_id INTEGER REFERENCES at_schedule_day_item(session_id),
            action TEXT NOT NULL, old_version INTEGER, new_version INTEGER,
            before_data TEXT, after_data TEXT NOT NULL,
            change_reason TEXT NOT NULL, changed_by VARCHAR(20), changed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        db.execute('CREATE INDEX ix_at_day_log_day ON at_schedule_day_log(schedule_day_id,log_id)')
        db.execute('CREATE INDEX ix_at_item_log_day ON at_schedule_day_item_log(schedule_day_id,log_id)')
        grouped = {}
        for r in old_items:
            grouped.setdefault((r['employee_code'],r['work_date']), []).append(r)
        for (emp, day), items in sorted(grouped.items()):
            current = [r for r in items if r['is_current'] and r['session_status']=='PUBLISHED']
            kinds = {r['day_type'] for r in current}
            if len(kinds)>1 or (kinds and kinds != {'WORK'} and len(current)>1):
                raise RuntimeError(f'Conflicting current session types for {emp} {day}')
            first, last = min(items,key=lambda r:(r['published_at'],r['session_id'])), max(items,key=lambda r:(r['published_at'],r['session_id']))
            version = max(r['session_version'] for r in items)
            day_id = db.execute('''INSERT INTO at_schedule_day(employee_code,work_date,day_type,status,version,created_by,created_at,updated_by,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?)''',(emp,day,next(iter(kinds),last['day_type']),'PUBLISHED' if current else 'CANCELLED',version,first['published_by'],first['published_at'],last['published_by'],last['published_at'])).lastrowid
            for r in items:
                reason = db.execute('SELECT reason FROM at_schedule_item WHERE schedule_item_id=?',(r['schedule_item_id'],)).fetchone()
                w = windows(r)
                db.execute('UPDATE at_schedule_day_item SET schedule_day_id=?,reason_snapshot=?,'+','.join(k+'=?' for k in WINDOW_KEYS)+' WHERE session_id=?',(day_id,reason[0] if reason else None,*w.values(),r['session_id']))
            # Migration baselines: no fabricated historical modification events.
            current_day = dict(db.execute('SELECT * FROM at_schedule_day WHERE schedule_day_id=?',(day_id,)).fetchone())
            saved = [dict(r) for r in db.execute('SELECT * FROM at_schedule_day_item WHERE schedule_day_id=? ORDER BY session_id',(day_id,))]
            db.execute('''INSERT INTO at_schedule_day_log(schedule_day_id,action,new_version,after_data,change_reason)
              VALUES(?,'MIGRATED',?,?,?)''',(day_id,version,dump({'day':current_day,'items':[r for r in saved if r['is_current']]}),'Imported existing day baseline; original history retained'))
            for r in saved:
                db.execute('''INSERT INTO at_schedule_day_item_log(schedule_day_id,session_id,previous_session_id,action,new_version,after_data,change_reason)
                    VALUES(?,?,?,'MIGRATED',?,?,?)''',(day_id,r['session_id'],r['supersedes_session_id'],r['session_version'],dump(r),'Imported existing frozen session'))
        # Reject future inserts not linked to their employee/day. Existing API retains session_id.
        db.execute('''CREATE TRIGGER at_day_item_require_day BEFORE INSERT ON at_schedule_day_item
          WHEN NOT EXISTS(SELECT 1 FROM at_schedule_day d WHERE d.schedule_day_id=NEW.schedule_day_id AND d.employee_code=NEW.employee_code AND d.work_date=NEW.work_date)
          BEGIN SELECT RAISE(ABORT,'Schedule day missing or mismatched'); END''')
        db.execute('''CREATE TRIGGER at_day_item_protect_day BEFORE UPDATE OF schedule_day_id,employee_code,work_date ON at_schedule_day_item
          WHEN NEW.schedule_day_id IS NOT OLD.schedule_day_id OR NEW.employee_code IS NOT OLD.employee_code OR NEW.work_date IS NOT OLD.work_date
          BEGIN SELECT RAISE(ABORT,'Published schedule day identity cannot change'); END''')
        # Verify exact preserved columns and every attendance reference.
        for old,new_name in RENAMES.items():
            if count(db,new_name)!=old_counts[old]: raise RuntimeError(f'Row count changed: {old}')
        if old_items:
            cols=list(old_items[0])
            if [dict(r) for r in db.execute('SELECT '+','.join(cols)+' FROM at_schedule_day_item ORDER BY session_id')]!=old_items:
                raise RuntimeError('Original session snapshots changed')
        for t,records in refs.items():
            if [tuple(r) for r in db.execute(f'SELECT * FROM {t} ORDER BY rowid')]!=records: raise RuntimeError(f'{t} changed')
        if db.execute('PRAGMA foreign_key_check').fetchone(): raise RuntimeError('Migration foreign-key verification failed')
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise RuntimeError('Database integrity check failed')
        result = {n:count(db,n) for n in sorted(set(RENAMES.values())|{'at_schedule_day','at_schedule_day_log','at_schedule_day_item_log'})}
        result.update({t+'_linked':db.execute(f'SELECT count(*) FROM {t} WHERE schedule_session_id IS NOT NULL').fetchone()[0] for t in refs})
        db.commit()
        return result
    except BaseException:
        db.rollback()
        raise


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',required=True,type=Path);p.add_argument('--apply',action='store_true');a=p.parse_args()
    path=a.db.expanduser().resolve()
    if not path.is_file(): p.error(f'Database not found: {path}')
    print('Database:',path)
    with sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=10) as source:
        if not a.apply:
            with sqlite3.connect(':memory:') as target:
                source.backup(target); print(json.dumps(migrate(target),indent=2))
            print('Preview only: source unchanged.')
        else:
            backup=path.with_name(path.name+'.before_schedule_days_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.bak')
            with sqlite3.connect(backup) as target: source.backup(target)
            print('Database backup:',backup)
            print(json.dumps(migrate(source),indent=2))
            print('Migration complete.')

if __name__=='__main__': main()
