#!/usr/bin/env python3
"""Read-only verification of the ESS code-primary-key database candidate."""
import argparse
import json
import sqlite3
from pathlib import Path
from migrate_code_primary_keys import ENT, R, TABLE_NAMES, UNKNOWN


def q(name):
    return '"' + name.replace('"', '""') + '"'


def verify(path):
    errors = []
    report = {}
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for old, (old_pk, code, _, _) in ENT.items():
            name = TABLE_NAMES.get(old, old)
            if name not in tables:
                errors.append(f'Missing canonical table: {name}'); continue
            columns = db.execute(f'PRAGMA table_info({q(name)})').fetchall()
            pk = [(r[1], r[2].upper()) for r in columns if r[5]]
            if pk != [(code, 'TEXT')]: errors.append(f'{name}: expected TEXT PK {code}, found {pk}')
            names = {r[1] for r in columns}
            if old_pk in names: errors.append(f'{name}: old PK column {old_pk} still exists')
            if 'public_code' in names: errors.append(f'{name}: redundant public_code still exists')
            if code in names:
                count, distinct, nulls = db.execute(f'SELECT count(*), count(DISTINCT {q(code)}), sum(CASE WHEN {q(code)} IS NULL OR trim({q(code)})=\'\' THEN 1 ELSE 0 END) FROM {q(name)}').fetchone()
                report[name] = {'primary_key': code, 'rows': count, 'distinct_codes': distinct}
                if count != distinct or nulls: errors.append(f'{name}: missing or duplicate entity codes')
        refs = 0
        for old, fields in R.items():
            table = TABLE_NAMES.get(old, old)
            if table not in tables: continue
            columns = {r[1]: r[2].upper() for r in db.execute(f'PRAGMA table_info({q(table)})')}
            for old_col, (col, target) in fields.items():
                if old_col in columns: errors.append(f'{table}.{old_col}: numeric reference still exists')
                if columns.get(col) != 'TEXT': errors.append(f'{table}.{col}: missing TEXT reference'); continue
                parent = TABLE_NAMES.get(target,target); pk = ENT[target][1]
                if parent not in tables or pk not in {r[1] for r in db.execute(f'PRAGMA table_info({q(parent)})')}:
                    errors.append(f'{parent}.{pk}: missing parent code'); continue
                n = db.execute(f'SELECT count(*) FROM {q(table)} a WHERE a.{q(col)} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {q(parent)} b WHERE b.{q(pk)}=a.{q(col)})').fetchone()[0]
                if n: errors.append(f'{table}.{col}: {n} unresolved references')
                refs += 1
        fk_count = sum(len(db.execute(f'PRAGMA foreign_key_list({q(t)})').fetchall()) for t in tables)
        if fk_count: errors.append(f'{fk_count} physical foreign keys remain')
        integrity = db.execute('PRAGMA integrity_check').fetchall()
        if integrity != [('ok',)]: errors.append(f'Integrity check failed: {integrity}')
        unknown = {}
        for table, cols in UNKNOWN.items():
            if table not in tables: continue
            actual = {r[1] for r in db.execute(f'PRAGMA table_info({q(table)})')}
            for col in cols:
                if col not in actual: continue
                n = db.execute(f'SELECT count(*) FROM {q(table)} WHERE {q(col)} IS NOT NULL').fetchone()[0]
                unknown[f'{table}.{col}'] = n
                if n: errors.append(f'{table}.{col}: unmapped non-null reference')
        # Check active template rules and rolling rules, not historical audit snapshots.
        def walk(obj):
            if isinstance(obj, dict):
                if 'shift_id' in obj: errors.append('Numeric shift_id in a live generation rule')
                if obj.get('shift_code') is not None and obj['shift_code'] not in shift_codes: errors.append('Unresolved shift_code in a live generation rule')
                for v in obj.values(): walk(v)
            elif isinstance(obj,list):
                for v in obj: walk(v)
        shift_codes = set()
        if 'at_shift' in tables and 'shift_code' in {r[1] for r in db.execute('PRAGMA table_info(at_shift)')}:
            shift_codes = {r[0] for r in db.execute('SELECT shift_code FROM at_shift')}
        for t, fields in [('at_schedule_template_item',['rule']),('at_schedule_rolling_rule',['weekly_json','overrides_json'])]:
            if t in tables:
                for row in db.execute(f'SELECT {", ".join(map(q,fields))} FROM {q(t)}'):
                    for v in row:
                        if v is not None: walk(json.loads(v))
        print(json.dumps({'database': str(path),'entities':report,'code_reference_columns_checked': refs,'physical_foreign_keys':fk_count,'integrity':integrity,'unused_legacy_rule_fields_non_null_counts':unknown,'errors':errors}, indent=2))
    return not errors

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--db',required=True,type=Path); a=p.parse_args()
    raise SystemExit(0 if verify(a.db.expanduser().resolve(strict=True)) else 1)
