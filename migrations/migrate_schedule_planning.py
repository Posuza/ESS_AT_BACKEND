"""Add independent design templates and operational schedule fields; SQLite only."""
import argparse, json, sqlite3
from pathlib import Path
from datetime import datetime, date, timedelta
from types import SimpleNamespace
import runpy

SCHEDULE_COLUMNS = {
    'operational': 'BOOLEAN NOT NULL DEFAULT 0', 'source_design_id': 'INTEGER', 'source_design_version': 'INTEGER',
    'target_scope': 'VARCHAR(12)', 'target_id': 'VARCHAR(20)', 'checkin_location_type': 'VARCHAR(12)',
    'checkin_location_id': 'INTEGER', 'checkout_location_type': 'VARCHAR(12)', 'checkout_location_id': 'INTEGER',
}
ITEM_COLUMNS = {'employee_code': 'VARCHAR(6)', 'checkin_location_type': 'VARCHAR(12)', 'checkin_location_id': 'INTEGER', 'checkout_location_type': 'VARCHAR(12)', 'checkout_location_id': 'INTEGER'}

def convert_assigned_calendars(db):
    # Only lossless, finite, single-target published calendars can be converted in place.
    # Keep IDs and existing rule rows for audit and attendance references.
    period_allows=runpy.run_path(str(Path(__file__).resolve().parents[1]/'app/services/schedule_period.py'))['schedule_period_allows']
    converted=0; skipped=[]
    for s in db.execute("SELECT * FROM at_schedule WHERE operational=0 AND is_active=1 AND is_current=1 AND lifecycle_status='PUBLISHED'").fetchall():
        sid=s['schedule_id']
        assignments=db.execute('SELECT * FROM at_schedule_assignment WHERE schedule_id=?',(sid,)).fetchall()
        if not assignments: continue
        if len(assignments)!=1:
            skipped.append((sid,'multiple assignments')); continue
        a=assignments[0]
        if not a['is_active'] or a['lifecycle_status']!='PUBLISHED' or not a['effective_to']:
            skipped.append((sid,'not a finite published assignment')); continue
        if db.execute('SELECT 1 FROM at_schedule_override WHERE schedule_assign_id=? AND is_active=1',(a['schedule_assign_id'],)).fetchone():
            skipped.append((sid,'existing exception workflow')); continue
        start=date.fromisoformat(a['effective_from']);end=date.fromisoformat(a['effective_to']);n=(end-start).days+1
        if not 1<=n<=366:
            skipped.append((sid,'date range outside 1–366 days')); continue
        cfg=dict(s)
        for k in ('period_start','period_end'):
            cfg[k]=date.fromisoformat(cfg[k]) if cfg[k] else None
        rules=db.execute("SELECT * FROM at_schedule_item WHERE schedule_id=? AND is_current=1 AND lifecycle_status='PUBLISHED'",(sid,)).fetchall()
        lookup={(r['match_type'],r['specific_date'],r['cycle_week'],r['weekday']):r for r in rules}
        generated=[]
        for j in range(n):
            d=start+timedelta(days=j);r=None
            if period_allows(SimpleNamespace(**cfg),d,start):
                r=lookup.get(('DATE',d.isoformat(),None,None))
                if r is None and s['period_type']=='MONTH': r=lookup.get(('CYCLE_DAY',None,(d.day-1)//7+1,d.isoweekday()))
                if r is None and s['period_type']=='WEEK' and s['period_count']>1:
                    elapsed=(d-(cfg['period_start'] or start)).days//7
                    if elapsed>=0: r=lookup.get(('CYCLE_DAY',None,elapsed%s['period_count']+1 if s['repeat_enabled'] else elapsed+1,d.isoweekday()))
                if r is None: r=lookup.get(('WEEKDAY',None,None,d.isoweekday()))
            if r is None: break
            generated.append((d.isoformat(),r))
        if len(generated)!=n:
            skipped.append((sid,'unconfigured dates; legacy meaning retained')); continue
        design=db.execute('SELECT design_id,version FROM at_schedule_design WHERE legacy_schedule_id=?',(sid,)).fetchone()
        if design is None: raise RuntimeError('Missing copied design')
        seq=db.execute('SELECT COALESCE(MAX(sequence_no),0) FROM at_schedule_item WHERE schedule_id=?',(sid,)).fetchone()[0]
        db.execute("UPDATE at_schedule_item SET is_current=0,lifecycle_status='RETIRED' WHERE schedule_id=? AND is_current=1 AND lifecycle_status='PUBLISHED'",(sid,))
        for j,(d,r) in enumerate(generated,1):
            db.execute("INSERT INTO at_schedule_item(schedule_id,sequence_no,match_type,specific_date,day_type,shift_id,work_mode,planned_start_time,planned_end_time,reason,supersedes_item_id) VALUES (?,?,'DATE',?,?,?,?,?,?,?,?)",(sid,seq+j,d,r['day_type'],r['shift_id'],r['work_mode'],r['planned_start_time'],r['planned_end_time'],r['reason'],r['schedule_item_id']))
        db.execute("UPDATE at_schedule SET operational=1,source_design_id=?,source_design_version=?,target_scope=?,target_id=?,checkin_location_type=?,checkin_location_id=?,checkout_location_type=?,checkout_location_id=?,period_type='DAY',period_count=1,design_type='CUSTOM',period_start=?,period_end=?,repeat_enabled=0,repeat_type=NULL,repeat_interval=1,version=version+1 WHERE schedule_id=?",(design['design_id'],design['version'],a['target_scope'],a['target_id'],a['checkin_location_type'],a['checkin_location_id'],a['checkout_location_type'],a['checkout_location_id'],a['effective_from'],a['effective_to'],sid))
        converted+=1
    for sid,why in skipped: print(f'Legacy schedule {sid} retained: {why}')
    return converted


def migrate(path, convert_assigned=False):
    path=Path(path).expanduser().resolve(strict=True)
    db=sqlite3.connect(path, timeout=15)
    backup=path.with_name(path.name+'.planning-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.bak')
    try:
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise RuntimeError('Source integrity check failed')
        with sqlite3.connect(backup) as dest: db.backup(dest)
        db.execute('BEGIN IMMEDIATE')
        for table,cols in [('at_schedule',SCHEDULE_COLUMNS),('at_schedule_item',ITEM_COLUMNS)]:
            existing={r[1] for r in db.execute(f'PRAGMA table_info({table})')}
            if not existing: raise RuntimeError('Missing '+table)
            for key,typ in cols.items():
                if key not in existing: db.execute(f'ALTER TABLE {table} ADD COLUMN {key} {typ}')
        site_columns={r[1] for r in db.execute('PRAGMA table_info(at_site_location)')}
        if site_columns and 'radius_status' not in site_columns:
            db.execute("ALTER TABLE at_site_location ADD COLUMN radius_status VARCHAR(255) NOT NULL DEFAULT '#16a34a-Green'")
        db.execute('''CREATE TABLE IF NOT EXISTS at_schedule_design (
          design_id INTEGER PRIMARY KEY, design_code VARCHAR(30) NOT NULL UNIQUE, design_name VARCHAR(100) NOT NULL,
          settings JSON NOT NULL, version INTEGER NOT NULL DEFAULT 1, is_active BOOLEAN NOT NULL DEFAULT 1,
          created_by VARCHAR(6) NOT NULL, updated_by VARCHAR(6), created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, legacy_schedule_id INTEGER UNIQUE)''')
        db.execute('''CREATE TABLE IF NOT EXISTS at_schedule_design_item (
          design_item_id INTEGER PRIMARY KEY, design_id INTEGER NOT NULL REFERENCES at_schedule_design(design_id),
          sequence_no INTEGER NOT NULL, rule JSON NOT NULL, UNIQUE(design_id,sequence_no))''')
        db.execute('DROP INDEX IF EXISTS uq_at_schedule_item_date_current')
        db.execute("CREATE UNIQUE INDEX uq_at_schedule_item_date_current ON at_schedule_item(schedule_id,specific_date) WHERE match_type='DATE' AND is_current=1 AND employee_code IS NULL")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_at_schedule_item_employee_date_current ON at_schedule_item(schedule_id,specific_date,employee_code) WHERE match_type='DATE' AND is_current=1 AND employee_code IS NOT NULL")
        db.row_factory=sqlite3.Row
        settings_keys=('period_type','period_count','design_type','period_start','period_end','repeat_enabled','repeat_type','repeat_interval','lifecycle_status')
        item_keys=('match_type','specific_date','cycle_week','weekday','day_type','shift_id','work_mode','planned_start_time','planned_end_time','reason')
        seeded=0
        for s in db.execute('SELECT * FROM at_schedule WHERE operational=0').fetchall():
            if db.execute('SELECT 1 FROM at_schedule_design WHERE legacy_schedule_id=?',(s['schedule_id'],)).fetchone(): continue
            code=s['schedule_code']; suffix=0
            while db.execute('SELECT 1 FROM at_schedule_design WHERE design_code=?',(code,)).fetchone():
                suffix+=1; tail=f'-L{s["schedule_id"]}-{suffix}'; code=s['schedule_code'][:30-len(tail)]+tail
            settings={k:s[k] for k in settings_keys}; settings['repeat_enabled']=bool(settings['repeat_enabled'])
            cur=db.execute('INSERT INTO at_schedule_design(design_code,design_name,settings,is_active,created_by,legacy_schedule_id) VALUES (?,?,?,?,?,?)',(code,s['schedule_name'],json.dumps(settings),s['is_active'],s['created_by'],s['schedule_id']))
            for n,i in enumerate(db.execute("SELECT * FROM at_schedule_item WHERE schedule_id=? AND is_current=1 AND lifecycle_status='PUBLISHED' ORDER BY sequence_no",(s['schedule_id'],)),1):
                db.execute('INSERT INTO at_schedule_design_item(design_id,sequence_no,rule) VALUES (?,?,?)',(cur.lastrowid,n,json.dumps({k:i[k] for k in item_keys})))
            seeded+=1
        converted=convert_assigned_calendars(db) if convert_assigned else 0
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise RuntimeError('Migration integrity check failed')
        db.commit()
        orphan=db.execute('SELECT count(*) FROM at_schedule_override o LEFT JOIN at_schedule_assignment a ON a.schedule_assign_id=o.schedule_assign_id WHERE a.schedule_assign_id IS NULL').fetchone()[0]
        print(f'Migrated; {seeded} designs copied. {converted} assigned calendars converted; legacy records preserved; orphan overrides: {orphan}. Backup: {backup}')
    except BaseException:
        db.rollback(); raise
    finally: db.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('database'); parser.add_argument('--convert-assigned',action='store_true',help='Convert eligible finite, single-target legacy calendars in place'); args=parser.parse_args(); migrate(args.database,args.convert_assigned)
