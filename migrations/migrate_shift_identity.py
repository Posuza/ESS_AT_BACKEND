#!/usr/bin/env python3
"""Run against the actual local SQLite database, with backend and workers stopped."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import sqlite3


def migrate(path: Path) -> None:
    path = path.expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError("Expected an existing database file")
    db = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=10)
    try:
        db.execute('PRAGMA foreign_keys=ON')
        columns = {r[1] for r in db.execute('PRAGMA table_info(at_shifts)')}
        old = {'shift_name_en', 'shift_name_th'}
        new = {'shift_code', 'shift_name'}
        breaks = {'break_start_time', 'break_end_time'}
        if new <= columns and not old & columns and breaks <= columns:
            print('Already migrated; no changes made.')
            return
        if not (old <= columns and not new & columns or new <= columns and not old & columns):
            raise RuntimeError('Unexpected at_shifts schema; no changes made.')
        # Online backup API captures committed WAL contents as well as the main file.
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        backup = path.with_name(path.name + '.before-shift-identity-' + stamp + '.bak')
        with sqlite3.connect(backup) as target:
            db.backup(target)
        print('Backup:', backup)
        db.execute('BEGIN IMMEDIATE')
        before_fk = set(db.execute('PRAGMA foreign_key_check'))
        before = db.execute('SELECT shift_id, ' + ('shift_name_en, shift_name_th' if old <= columns else 'shift_code, shift_name') + ' FROM at_shifts ORDER BY shift_id').fetchall()
        if any(not str(code or '').strip() or not str(name or '').strip() or len(code.strip()) > 32 or len(name.strip()) > 100 for _,code,name in before):
            raise RuntimeError('Empty or oversized existing shift identity; review the original data before migrating.')
        if old <= columns:
            db.execute('ALTER TABLE at_shifts RENAME COLUMN shift_name_en TO shift_code')
            db.execute('ALTER TABLE at_shifts RENAME COLUMN shift_name_th TO shift_name')
        for field in sorted(breaks - columns):
            db.execute(f'ALTER TABLE at_shifts ADD COLUMN {field} TIME NULL')
        after = db.execute('SELECT shift_id, shift_code, shift_name FROM at_shifts ORDER BY shift_id').fetchall()
        if before != after:
            raise RuntimeError('Shift IDs or existing values changed unexpectedly.')
        if set(db.execute('PRAGMA foreign_key_check')) != before_fk:
            raise RuntimeError('Foreign-key check changed unexpectedly.')
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('SQLite integrity check failed.')
        db.commit()
        print(f'SUCCESS: {len(after)} shifts migrated; IDs and original values preserved.')
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path, help='Path to the actual SQLite database used by the backend')
    migrate(parser.parse_args().database)
