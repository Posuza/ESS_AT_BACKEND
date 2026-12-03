#!/usr/bin/env python3
"""Read-only SQLite preflight: verify schema before installing/running the backend."""
import argparse
import sqlite3
from pathlib import Path

REQUIRED = {
    'at_shifts': 'shift_code', 'at_shift_template': 'shift_template_code',
    'at_schedule': 'schedule_code', 'at_schedule_template': 'schedule_template_code',
    'at_schedule_template_item': 'schedule_template_item_code',
    'at_schedule_day': 'day_code', 'at_schedule_day_item': 'day_item_code',
}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, type=Path)
    args=parser.parse_args()
    path=args.db.resolve(strict=True)
    with sqlite3.connect(path.as_uri()+'?mode=ro', uri=True) as db:
        failures=[]
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]: failures.append('SQLite integrity check failed')
        for table,column in REQUIRED.items():
            cols={r[1] for r in db.execute(f'PRAGMA table_info({table})')}
            if column not in cols or 'public_code' in cols or any(c.startswith('legacy_') and c.endswith('_code') for c in cols):
                failures.append(f'{table}: canonical code cleanup required');continue
            count,nonnull=db.execute(f'SELECT COUNT(*),COUNT({column}) FROM {table}').fetchone()
            if count!=nonnull:failures.append(f'{table}: missing code')
            print(f'{table}: {nonnull}/{count} {column} values')
        tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        fks=sum(len(db.execute('PRAGMA foreign_key_list("'+t.replace('"','""')+'")').fetchall()) for t in tables)
        print('Physical foreign keys:',fks)
        if fks: failures.append('Run the foreign-key removal migration first')
        if failures: raise SystemExit('\n'.join(failures))
        print('Database preflight OK (read-only).')
if __name__=='__main__':main()
