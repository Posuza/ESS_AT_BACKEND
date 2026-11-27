"""Remove redundant, unassigned legacy templates from a migrated SQLite TEST database.

Dry-run by default. Keep history, operational schedules, all Designs, and any
legacy records still used by a structured reference. Unconverted assignments block cleanup.
"""
import argparse
import sqlite3
from pathlib import Path
from datetime import datetime


def qi(value):
    return '"' + value.replace('"', '""') + '"'


def schema(db):
    return {name: {r[1] for r in db.execute(f'PRAGMA table_info({qi(name)})')}
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def referenced(db, columns, identifiers, accepted, skip=()):
    if not identifiers:
        return []
    placeholders = ','.join('?' for _ in identifiers)
    found = []
    for table, names in columns.items():
        for col in names & accepted:
            if (table, col) in skip:
                continue
            if db.execute(f'SELECT 1 FROM {qi(table)} WHERE {qi(col)} IN ({placeholders}) LIMIT 1', identifiers).fetchone():
                found.append(f'{table}.{col}')
    return found


def cleanup(path, apply=False):
    path = Path(path).expanduser().resolve(strict=True)
    db = sqlite3.connect(path, timeout=15)
    db.execute('PRAGMA foreign_keys=ON')
    db.row_factory = sqlite3.Row
    try:
        cols = schema(db)
        if 'operational' not in cols.get('at_schedule', ()) or 'legacy_schedule_id' not in cols.get('at_schedule_design', ()):
            raise RuntimeError('Run migrate_schedule_planning.py first.')
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Source database integrity check failed.')
        before_fk = {tuple(row) for row in db.execute('PRAGMA foreign_key_check')}
        if apply:
            backup = path.with_name(path.name + '.legacy-cleanup-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.bak')
            with sqlite3.connect(backup) as dest:
                db.backup(dest)
            print('Backup:', backup)
        db.execute('BEGIN IMMEDIATE')
        # Do not retire a schedule that still has an assignment. The first migration
        # converts supported assignments; unsupported ranges must be reviewed first.
        remaining = db.execute("SELECT a.schedule_assign_id FROM at_schedule_assignment a JOIN at_schedule s ON s.schedule_id=a.schedule_id WHERE s.operational=0").fetchall()
        if remaining:
            raise RuntimeError(f"Unconverted legacy assignments: {[r[0] for r in remaining]}. Convert or review before cleanup.")
        deleted = retained = orphan_archived = 0
        # Protect the old identifiers wherever the existing schema records them.
        for row in db.execute('SELECT schedule_id,schedule_code FROM at_schedule WHERE operational=0 ORDER BY schedule_id').fetchall():
            sid, code = row
            item_ids = [r[0] for r in db.execute('SELECT schedule_item_id FROM at_schedule_item WHERE schedule_id=?', (sid,))]
            design = db.execute('SELECT design_id FROM at_schedule_design WHERE legacy_schedule_id=?', (sid,)).fetchone()
            reasons = [] if design else ['no migrated design']
            reasons += referenced(db, cols, [sid], {'schedule_id','planned_schedule_id','attendance_schedule_id','supersedes_schedule_id'}, {('at_schedule','schedule_id'),('at_schedule_item','schedule_id')})
            reasons += referenced(db, cols, item_ids, {'schedule_item_id','planned_schedule_item_id'}, {('at_schedule_item','schedule_item_id')})
            # SQLite INTEGER PRIMARY KEY can reuse a deleted maximum ID. Retain
            # high-water rows to protect historical references and design lineage.
            if sid == db.execute('SELECT MAX(schedule_id) FROM at_schedule').fetchone()[0] or (item_ids and max(item_ids) == db.execute('SELECT MAX(schedule_item_id) FROM at_schedule_item').fetchone()[0]):
                reasons.append('identifier high-water mark')
            # Supersession links from outside the candidate schedule must survive.
            if db.execute('SELECT 1 FROM at_schedule_item WHERE schedule_id<>? AND supersedes_item_id IN (SELECT schedule_item_id FROM at_schedule_item WHERE schedule_id=?) LIMIT 1',(sid,sid)).fetchone():
                reasons.append('external item history')
            # Additional declared foreign keys (including differently named columns).
            for table in cols:
                for fk in db.execute(f'PRAGMA foreign_key_list({qi(table)})'):
                    parent, source, target = fk[2:5]
                    if parent == 'at_schedule' and table != 'at_schedule_item' and table != 'at_schedule_design':
                        if target in ('schedule_id', None) and referenced(db, {table:{source}}, [sid], {source}):
                            reasons.append(f'{table}.{source}')
                    elif parent == 'at_schedule_item' and table != 'at_schedule_item' and target in ('schedule_item_id',None):
                        if referenced(db,{table:{source}},item_ids,{source}): reasons.append(f'{table}.{source}')
            if reasons:
                retained += 1
                if design:
                    print('ARCHIVE', code, ':', ', '.join(sorted(set(reasons))))
                    if apply:
                        db.execute("UPDATE at_schedule SET is_active=0,is_current=0,lifecycle_status='RETIRED' WHERE schedule_id=?",(sid,))
                        db.execute("UPDATE at_schedule_item SET is_current=0,lifecycle_status='RETIRED' WHERE schedule_id=?",(sid,))
                else:
                    raise RuntimeError(f'Missing migrated design for {code}; run planning migration first')
                continue
            print('REMOVE', code, f'({len(item_ids)} duplicate rules; design {design[0]} retained)')
            if apply:
                db.execute('UPDATE at_schedule_design SET legacy_schedule_id=NULL WHERE legacy_schedule_id=?',(sid,))
                db.execute('DELETE FROM at_schedule_item WHERE schedule_id=?',(sid,))
                db.execute('DELETE FROM at_schedule WHERE schedule_id=?',(sid,))
            deleted += 1
        # An orphan cannot be mapped to a valid calendar. Quarantine it instead
        # of inventing an employee assignment or approving a pending request.
        for row in db.execute('SELECT o.override_id FROM at_schedule_override o LEFT JOIN at_schedule_assignment a ON a.schedule_assign_id=o.schedule_assign_id WHERE a.schedule_assign_id IS NULL AND o.is_active=1').fetchall():
            oid = row[0]
            print('ARCHIVE orphan exception', oid)
            if apply:
                db.execute('UPDATE at_schedule_override SET is_active=0 WHERE override_id=?',(oid,))
            orphan_archived += 1
        if apply:
            if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or {tuple(row) for row in db.execute('PRAGMA foreign_key_check')}-before_fk:
                raise RuntimeError('Cleanup introduced integrity errors; rolling back.')
            db.commit()
        else: db.rollback()
        print(f'{"Applied" if apply else "Dry run"}: {deleted} redundant schedules, {retained} retained legacy schedules, {orphan_archived} orphan exceptions quarantined/would be quarantined.')
    except BaseException:
        db.rollback(); raise
    finally: db.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database')
    parser.add_argument('--apply',action='store_true',help='Back up the database and apply cleanup')
    args=parser.parse_args();cleanup(args.database,args.apply)
