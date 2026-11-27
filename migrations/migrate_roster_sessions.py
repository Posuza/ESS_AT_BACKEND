"""Additive SQLite migration for roster planning. Does not activate attendance cutover."""
import argparse
import sqlite3
from datetime import datetime
from contextlib import closing
from pathlib import Path


def migrate(db):
    def add(table, column, definition):
        if column not in {r[1] for r in db.execute(f'PRAGMA table_info({table})')}:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    db.execute('BEGIN IMMEDIATE')
    try:
        for table in ('at_schedule','at_schedule_item','at_time_record','at_work_readiness','employees'):
            if not db.execute('SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=?',(table,)).fetchone():
                raise RuntimeError(f'Missing prerequisite table {table}')
        add('at_schedule','roster_managed','INTEGER NOT NULL DEFAULT 0 CHECK(roster_managed IN (0,1))')
        add('at_schedule_item','shift_sequence','INTEGER NOT NULL DEFAULT 1 CHECK(shift_sequence > 0)')
        db.execute('''CREATE TABLE IF NOT EXISTS at_schedule_member (
            membership_id INTEGER PRIMARY KEY, schedule_id INTEGER NOT NULL REFERENCES at_schedule(schedule_id),
            employee_code VARCHAR(20) NOT NULL REFERENCES employees(employee_code),
            effective_from DATE NOT NULL, effective_to DATE NOT NULL,
            assigned_by VARCHAR(20) NOT NULL, assigned_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(effective_to >= effective_from), UNIQUE(schedule_id,employee_code,effective_from))''')
        db.execute('CREATE INDEX IF NOT EXISTS ix_roster_member_employee_dates ON at_schedule_member(employee_code,effective_from,effective_to)')
        db.execute('''CREATE TABLE IF NOT EXISTS at_schedule_session (
            session_id INTEGER PRIMARY KEY, schedule_id INTEGER NOT NULL REFERENCES at_schedule(schedule_id),
            membership_id INTEGER NOT NULL REFERENCES at_schedule_member(membership_id),
            schedule_item_id INTEGER NOT NULL REFERENCES at_schedule_item(schedule_item_id),
            employee_code VARCHAR(20) NOT NULL REFERENCES employees(employee_code), work_date DATE NOT NULL,
            shift_sequence INTEGER NOT NULL CHECK(shift_sequence > 0), shift_id INTEGER REFERENCES at_shifts(shift_id),
            day_type VARCHAR(10) NOT NULL CHECK(day_type IN ('WORK','OFF','HOLIDAY')), work_mode VARCHAR(10),
            schedule_code TEXT NOT NULL, schedule_name TEXT NOT NULL, shift_code TEXT, shift_name TEXT,
            planned_start_at DATETIME, planned_end_at DATETIME,
            checkin_location_type TEXT, checkin_location_id INTEGER, checkin_location_name TEXT,
            checkout_location_type TEXT, checkout_location_id INTEGER, checkout_location_name TEXT,
            shift_rules_snapshot TEXT, location_rules_snapshot TEXT,
            session_version INTEGER NOT NULL DEFAULT 1, supersedes_session_id INTEGER REFERENCES at_schedule_session(session_id),
            is_current INTEGER NOT NULL DEFAULT 1 CHECK(is_current IN (0,1)),
            session_status TEXT NOT NULL DEFAULT 'PUBLISHED', published_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            published_by VARCHAR(20) NOT NULL, change_reason TEXT,
            CHECK((day_type='WORK' AND shift_id IS NOT NULL AND planned_start_at IS NOT NULL AND planned_end_at > planned_start_at)
              OR (day_type IN ('OFF','HOLIDAY') AND shift_id IS NULL AND planned_start_at IS NULL AND planned_end_at IS NULL)))''')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS uq_roster_session_current ON at_schedule_session(employee_code,work_date,shift_sequence) WHERE is_current=1')
        db.execute('CREATE INDEX IF NOT EXISTS ix_roster_session_schedule_date ON at_schedule_session(schedule_id,work_date,employee_code)')
        db.execute('CREATE INDEX IF NOT EXISTS ix_roster_session_employee_time ON at_schedule_session(employee_code,planned_start_at,planned_end_at) WHERE is_current=1')
        for table in ('at_time_record','at_work_readiness'):
            add(table,'schedule_session_id','INTEGER REFERENCES at_schedule_session(session_id)')
            db.execute(f'CREATE INDEX IF NOT EXISTS ix_{table}_session ON {table}(schedule_session_id)')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS uq_time_record_session ON at_time_record(schedule_session_id) WHERE schedule_session_id IS NOT NULL')
        # Existing rows retain sequence 1. Legacy weekday/cycle indexes remain intact.
        db.execute('DROP INDEX IF EXISTS uq_at_schedule_item_employee_date_current')
        db.execute('DROP INDEX IF EXISTS uq_at_schedule_item_date_current')
        db.execute("CREATE UNIQUE INDEX uq_at_schedule_item_employee_date_current ON at_schedule_item(schedule_id,specific_date,employee_code,shift_sequence) WHERE match_type='DATE' AND is_current=1 AND employee_code IS NOT NULL")
        db.execute("CREATE UNIQUE INDEX uq_at_schedule_item_date_current ON at_schedule_item(schedule_id,specific_date,shift_sequence) WHERE match_type='DATE' AND is_current=1 AND employee_code IS NULL")
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise RuntimeError('Integrity check failed')
        db.commit()
    except BaseException:
        db.rollback(); raise

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('database',type=Path); parser.add_argument('--apply',action='store_true'); args=parser.parse_args()
    path=args.database.resolve(strict=True)
    if not args.apply: print(f'Preview: additive roster migration for {path}. Stop backend and rerun with --apply.'); raise SystemExit(0)
    backup=path.with_name(path.name+'.before-roster-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.bak')
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        with closing(sqlite3.connect(backup)) as out: db.backup(out)
        migrate(db)
    print(f'Migration completed. Backup: {backup}')
