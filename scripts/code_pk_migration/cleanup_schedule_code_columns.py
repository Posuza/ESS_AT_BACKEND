#!/usr/bin/env python3
"""Canonical scheduling codes: remove redundant code columns, preserve IDs and history.
SQLite only; preview by default. Stop backend and close database editors before applying.
Requires the earlier public-code migration, not the earlier rename script.
Do not restart the backend until its mappings and code writers have been updated.
"""
import argparse
import datetime as dt
import json
from pathlib import Path
import re
import sqlite3

SEQ='at_schedule_code_sequence'
DAY='at_schedule_day'
ITEM='at_schedule_day_item'
# table, primary key, current generated column, canonical column, prefix, legacy column
SPECS=[
 ('at_shifts','shift_id','public_code','shift_code','sh','shift_code'),
 ('at_shift_template','template_id','public_code','shift_template_code','sht','template_code'),
 ('at_schedule','schedule_id','public_code','schedule_code','sch','schedule_code'),
 ('at_schedule_template','design_id','public_code','schedule_template_code','scht','design_code'),
 ('at_schedule_template_item','design_item_id','template_item_code','schedule_template_item_code','schti',None),
]
ENTITIES=[(t,pk,new,p) for t,pk,old,new,p,legacy in SPECS]
VIEW_SPECS=[
          ('v_at_shift','at_shifts',['shift_id','public_code','shift_name','template_id','start_time','end_time','crosses_midnight'],{'public_code':'shift_public_code','shift_code':'legacy_shift_code'}),
          ('v_at_shift_template','at_shift_template',['template_id','public_code','template_name','start_time','end_time','crosses_midnight'],{'public_code':'shift_template_code','template_code':'legacy_template_code'}),
          ('v_at_schedule','at_schedule',['schedule_id','public_code','schedule_name','source_design_id'],{'public_code':'schedule_public_code','schedule_code':'legacy_schedule_code'}),
          ('v_at_schedule_template','at_schedule_template',['design_id','public_code','design_name','version','settings'],{'design_id':'schedule_template_id','public_code':'schedule_template_code','design_name':'schedule_template_name','design_code':'legacy_design_code'}),
          ('v_at_schedule_template_item','at_schedule_template_item',['design_item_id','template_item_code','design_id','sequence_no','rule'],{'design_item_id':'schedule_template_item_id','design_id':'schedule_template_id'}),
          ('v_at_schedule_day',DAY,['schedule_day_id','day_code','employee_code','work_date','day_type','status','version'],{}),
          ('v_at_schedule_day_item',ITEM,['session_id','day_item_code','schedule_day_id','employee_code','work_date','shift_sequence','session_version','is_current','session_status','day_type','shift_name','planned_start_at','planned_end_at','checkin_open_at','checkin_close_at','checkout_open_at','checkout_close_at','checkin_location_type','checkin_location_id','checkin_location_name','checkout_location_type','checkout_location_id','checkout_location_name'],{'session_id':'schedule_day_item_id','schedule_code':'legacy_schedule_code_snapshot','shift_code':'legacy_shift_code_snapshot'})]

def require(ok,msg):
    if not ok: raise RuntimeError(msg)

def q(s): return '"'+s.replace('"','""')+'"'

def cols(db,t): return [r[1] for r in db.execute(f'PRAGMA table_info({q(t)})')]

def snapshot(db):
    # All business data, including historical snapshots and numeric references.
    return {t:db.execute(f'SELECT * FROM {q(t)} ORDER BY rowid').fetchall() for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name<>?",(SEQ,)).fetchall()}

def inspect(db):
    require(db.execute('PRAGMA integrity_check').fetchall()==[('ok',)],'Integrity check failed')
    require(not db.execute('PRAGMA foreign_key_check').fetchone(),'Foreign-key violation')
    report={}; floors={}
    for t,pk,c,p in ENTITIES:
        values=[r[0] for r in db.execute(f'SELECT {q(c)} FROM {q(t)}')]
        require(all(isinstance(v,str) and re.fullmatch(p+r'[0-9]{6,}',v) and int(v[len(p):])>0 and v==f'{p}{int(v[len(p):]):06d}' for v in values),f'Invalid or missing code: {t}')
        require(len(values)==len(set(values)),f'Duplicate code in {t}: manual mapping required; no automatic renumbering')
        floors[p]=max((int(v[len(p):]) for v in values),default=0)
        report[t]={'rows':len(values),'unique_codes':len(set(values))}
    days={}
    for did,emp,wd,code in db.execute(f'SELECT schedule_day_id,employee_code,work_date,day_code FROM {DAY}'):
        require(code==f'D{emp}{dt.date.fromisoformat(wd):%d%m%Y}',f'Invalid day code at {did}')
        require(code not in floors,f'Duplicate day code: {code}')
        days[did]=(emp,wd,code); floors[code]=0
    report[DAY]={'rows':len(days),'unique_codes':len(days)}
    items={}; versions=set(); current=set(); groups={}
    for sid,did,emp,wd,code,v,prev,active in db.execute(f'SELECT session_id,schedule_day_id,employee_code,work_date,day_item_code,session_version,supersedes_session_id,is_current FROM {ITEM}'):
        require(did in days and days[did][:2]==(emp,wd),f'Day identity mismatch: session {sid}')
        parent=days[did][2]
        require(isinstance(code,str) and re.fullmatch(re.escape(parent)+r'-[1-9][0-9]*',code),f'Invalid item code: session {sid}')
        require((code,v) not in versions,f'Duplicate item code/version {code}/{v}')
        require(not active or code not in current,f'Duplicate current item {code}')
        versions.add((code,v));
        if active: current.add(code)
        items[sid]=(did,code,v,prev); groups.setdefault(code,[]).append(sid)
        floors[parent]=max(floors[parent],int(code.rsplit('-',1)[1]))
    for sid,(did,code,v,prev) in items.items():
        if prev is not None:
            require(prev in items and items[prev][0]==did and items[prev][2]<v,f'Invalid revision chain: {sid}')
    for code,sids in groups.items():
        roots=[s for s in sids if items[s][3] not in sids]
        require(len(roots)==1,f'Unrelated items share {code}; manual review required')
        parents=[items[s][3] for s in sids if items[s][3] in sids]
        require(len(parents)==len(set(parents)),f'Branched revision history for {code}')
    report[ITEM]={'rows':len(items),'unique_codes':len(groups),'current_codes':len(current)}
    seq=dict(db.execute(f'SELECT sequence_key,last_no FROM {SEQ}'))
    require(all(k in seq for k in floors),'Missing sequence: cannot safely reconstruct deleted-code high-water mark')
    require(all(type(v)==int and v>=0 for v in seq.values()),'Invalid sequence counter')
    return report,floors,seq

def index_check(db,t,name,columns,partial=False):
    match=[r for r in db.execute(f'PRAGMA index_list({q(t)})') if r[1]==name]
    require(len(match)==1 and match[0][2]==1 and bool(match[0][4])==partial,f'Missing or incorrect unique index {name}')
    require([r[2] for r in db.execute(f'PRAGMA index_info({q(name)})')]==columns,f'Wrong index columns {name}')
    if partial:
        sql=db.execute('SELECT sql FROM sqlite_master WHERE name=?',(name,)).fetchone()[0]
        require(re.search(r'WHERE\s+is_current\s*=\s*1\s*$',sql,re.I),f'Wrong current index {name}')

def replace_trigger(db,name,old,new):
    row=db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?",(name,)).fetchone()
    require(row,f'Missing trigger {name}')
    sql=row[0]
    if new in sql: return
    require(sql.count(old)==1,f'Unexpected trigger definition: {name}')
    db.execute(f'DROP TRIGGER {q(name)}'); db.execute(sql.replace(old,new,1))

def legacy_name(name):
    return 'legacy_'+name


def rename(db,t,old,new):
    require(old in cols(db,t) and new not in cols(db,t),f'Unsafe rename: {t}.{old} -> {new}')
    db.execute(f'ALTER TABLE {q(t)} RENAME COLUMN {q(old)} TO {q(new)}')


def remove_generated_views(db):
    removed=[]
    for name,t,front,aliases in VIEW_SPECS:
        row=db.execute("SELECT type,sql FROM sqlite_master WHERE name=?",(name,)).fetchone()
        if row is None: continue
        require(row[0]=='view',f'Unexpected object: {name}')
        columns=cols(db,t)
        require(all(c in columns for c in front),f'Unexpected view source {t}')
        ordered=front+[c for c in columns if c not in front]
        fields=', '.join(q(c)+(f' AS {q(aliases[c])}' if c in aliases else '') for c in ordered)
        expected=f'CREATE VIEW {q(name)} AS SELECT {fields} FROM {q(t)}'
        require(row[1]==expected,f'Custom view {name}: review before migration; not removed')
        db.execute(f'DROP VIEW {q(name)}'); removed.append(name)
    return removed


def harden(db):
    # Recreate only the allocator arithmetic, leaving all revision guards intact.
    for t,pk,c,p in ENTITIES:
        name=f'pc_{t}_allocate'
        sql=db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?",(name,)).fetchone()
        require(sql is not None,f'Missing allocator {name}')
        # SQLite may quote column names when ALTER TABLE rewrites triggers.
        old=f"UPDATE {SEQ} SET last_no=last_no+1 WHERE sequence_key='{p}';"
        new=f"UPDATE {SEQ} SET last_no=MAX(last_no,COALESCE((SELECT MAX(CAST(substr({q(c)},{len(p)+1}) AS INTEGER)) FROM {q(t)}),0))+1 WHERE sequence_key='{p}';"
        if old in sql[0]: replace_trigger(db,name,old,new)
        else: require('SET last_no=MAX(last_no,COALESCE' in sql[0],f'Unknown allocator: {name}')
    parent=f'(SELECT day_code FROM {DAY} WHERE schedule_day_id=NEW.schedule_day_id)'
    old=f'UPDATE {SEQ} SET last_no=last_no+1 WHERE sequence_key={parent}'
    new=f'UPDATE {SEQ} SET last_no=MAX(last_no,COALESCE((SELECT MAX(CAST(substr(day_item_code,length({parent})+2) AS INTEGER)) FROM {ITEM} WHERE schedule_day_id=NEW.schedule_day_id),0))+1 WHERE sequence_key={parent}'
    replace_trigger(db,'pc_item_allocate',old,new)
    guard=f'''CREATE TRIGGER pc_sequence_no_replace BEFORE INSERT ON {SEQ}
WHEN EXISTS(SELECT 1 FROM {SEQ} WHERE sequence_key=NEW.sequence_key)
BEGIN SELECT RAISE(ABORT,'Public sequence already exists'); END'''
    row=db.execute("SELECT sql FROM sqlite_master WHERE name='pc_sequence_no_replace'").fetchone()
    require(not row or row[0]==guard,'Unexpected sequence guard')
    if not row: db.execute(guard)


def split_fields(sql):
    """Split CREATE TABLE definitions on top-level commas, respecting quotes/checks."""
    start=sql.index('('); fields=[]; depth=0; quote=None; last=start+1; i=last
    while i<len(sql):
        c=sql[i]
        if quote:
            if c==quote:
                if i+1<len(sql) and sql[i+1]==quote: i+=2; continue
                quote=None
        elif c in ('"',"'",'`'): quote=c
        elif c=='(': depth+=1
        elif c==')':
            if depth==0:
                fields.append(sql[last:i].strip()); return fields,sql[i+1:]
            depth-=1
        elif c==',' and depth==0:
            fields.append(sql[last:i].strip()); last=i+1
        i+=1
    raise RuntimeError('Unexpected CREATE TABLE definition')


def field_name(s):
    m=re.match(r'^\s*(?:"([^"]+)"|`([^`]+)`|([A-Za-z_][A-Za-z_0-9]*))',s)
    require(m is not None,f'Unknown SQL field: {s}')
    return next(x for x in m.groups() if x is not None)


def rows_by_columns(db,t,columns):
    return db.execute(f'SELECT {", ".join(map(q,columns))} FROM {q(t)} ORDER BY rowid').fetchall()


def capture(db,excluded):
    return {t:(tuple(c for c in cols(db,t) if c not in excluded.get(t,())), rows_by_columns(db,t,[c for c in cols(db,t) if c not in excluded.get(t,())])) for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name<>? ORDER BY name",(SEQ,)).fetchall()}


def rebuild(db,t,pk,code,legacy):
    sql=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(t,)).fetchone()[0]
    fields,tail=split_fields(sql)
    require(not tail.strip(),f'Unexpected table options for {t}')
    columns=cols(db,t)
    require(pk in columns and code in columns,f'Missing identity columns in {t}')
    drop=legacy is not None and legacy in columns
    if not drop and columns[:2]==[pk,code]: return False
    defs={field_name(f):f for f in fields if field_name(f) in columns}
    require(len(defs)==len(columns),f'Unexpected column definitions in {t}')
    other=[f for f in fields if field_name(f) not in columns]
    if drop:
        # No unexpected constraint, foreign key, index or trigger may be discarded.
        require(not any(re.search(r'\b'+re.escape(legacy)+r'\b',f,re.I) for f in other),f'Legacy column in table-level constraint: {t}')
    ordered=[pk,code]+[c for c in columns if c not in (pk,code,legacy)]
    objects=[]
    for typ,name,definition in db.execute("SELECT type,name,sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL ORDER BY type,name",(t,)).fetchall():
        if drop and re.search(r'\b'+re.escape(legacy)+r'\b',definition,re.I):
            known={'at_shifts':'ux_at_shifts_shift_code','at_shift_template':'ux_at_shift_templates_template_code'}
            require(typ=='index' and known.get(t)==name,f'Unexpected reference to removed column: {name}')
            continue
        objects.append((name,definition))
    temp='_canonical_rebuild_'+t
    require(not db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(temp,)).fetchone(),f'Temporary table already exists: {temp}')
    db.execute(f'CREATE TABLE {q(temp)} ('+',\n'.join([defs[c] for c in ordered]+other)+')')
    keys=', '.join(map(q,ordered))
    db.execute(f'INSERT INTO {q(temp)} ({keys}) SELECT {keys} FROM {q(t)}')
    # With FK enforcement off for the rebuild, other tables retain their original target names.
    db.execute(f'DROP TABLE {q(t)}')
    db.execute('PRAGMA legacy_alter_table=ON')
    db.execute(f'ALTER TABLE {q(temp)} RENAME TO {q(t)}')
    db.execute('PRAGMA legacy_alter_table=OFF')
    for name,definition in objects: db.execute(definition)
    require(cols(db,t)==ordered,f'Unexpected column order in {t}')
    return True


def run(db):
    require(sqlite3.sqlite_version_info >= (3,26,0),'SQLite 3.26+ required')
    require(not db.in_transaction,'Unexpected open transaction')
    db.execute('PRAGMA foreign_keys=OFF')
    db.execute('PRAGMA legacy_alter_table=OFF')
    db.execute('BEGIN IMMEDIATE')
    try:
        require(not db.execute('PRAGMA foreign_key_check').fetchone(),'Original foreign-key violation')
        changed=[]; removed=[]; rebuilt=[]; dropped=[]
        # Accept pre-rename, previously renamed, and already cleaned databases.
        if any(old in cols(db,t) for t,pk,old,new,p,legacy in SPECS):
            removed=remove_generated_views(db)
        for t,pk,old,new,p,legacy in SPECS:
            c=cols(db,t)
            if old in c:
                if legacy:
                    require(legacy in c and legacy_name(legacy) not in c,f'Unexpected legacy layout: {t}')
                    rename(db,t,legacy,legacy_name(legacy))
                rename(db,t,old,new); changed.append(f'{t}.{old} -> {new}')
            else:
                require(new in c,f'Missing canonical column: {t}.{new}')
        report,floors,seq=inspect(db)
        for t,pk,c,p in ENTITIES: index_check(db,t,f'pc_{t}_unique',[c])
        index_check(db,DAY,'pc_day_unique',['day_code'])
        index_check(db,ITEM,'pc_day_item_version',['day_item_code','session_version'])
        index_check(db,ITEM,'pc_day_item_current',['day_item_code'],True)
        repairs={}
        for key,floor in floors.items():
            if seq[key]<floor:
                db.execute(f'UPDATE {SEQ} SET last_no=? WHERE sequence_key=?',(floor,key)); repairs[key]=[seq[key],floor]
        harden(db)
        exclusions={t:[legacy_name(legacy)] for t,pk,old,new,p,legacy in SPECS if legacy}
        before=capture(db,exclusions)
        # Preserve FK definitions on every table, including all external references.
        fk_before={t:db.execute(f'PRAGMA foreign_key_list({q(t)})').fetchall() for t in before}
        for t,pk,old,new,p,legacy in SPECS:
            old_name=legacy_name(legacy) if legacy else None
            if old_name and old_name in cols(db,t): dropped.append(f'{t}.{old_name}')
            if rebuild(db,t,pk,new,old_name): rebuilt.append(t)
        for t,(names,rows) in before.items():
            require(set(cols(db,t))==set(names),f'Unexpected remaining columns in {t}')
            require(rows_by_columns(db,t,names)==rows,f'Data changed in {t}')
            require(db.execute(f'PRAGMA foreign_key_list({q(t)})').fetchall()==fk_before[t],f'Foreign keys changed in {t}')
        for t,pk,c,p in ENTITIES: index_check(db,t,f'pc_{t}_unique',[c])
        inspect(db)
        # Force view compilation so invalid external views cause a rollback.
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='view'").fetchall():
            db.execute(f'SELECT * FROM {q(name)} LIMIT 0')
        links={t:db.execute(f'SELECT count(*) FROM {t} WHERE schedule_session_id IS NOT NULL').fetchone()[0] for t in ('at_time_record','at_work_readiness')}
        db.commit()
        return {'renamed':changed,'removed_columns':dropped,'reordered_tables':rebuilt,'removed_generated_views':removed,'sequence_repairs':repairs,'tables':report,'linked_records':links,'all_remaining_business_values_preserved':True}
    except BaseException:
        db.rollback(); raise
    finally:
        db.execute('PRAGMA legacy_alter_table=OFF')
        db.execute('PRAGMA foreign_keys=ON')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',required=True,type=Path);p.add_argument('--apply',action='store_true');a=p.parse_args()
    path=a.db.expanduser().resolve();require(path.is_file(),f'Not found: {path}')
    print('Database:',path,flush=True)
    with sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=15) as source:
        if a.apply:
            backup=path.with_name(path.name+'.before_clean_codes_'+dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.bak')
            with sqlite3.connect(backup) as target: source.backup(target)
            print('Backup:',backup,flush=True); print(json.dumps(run(source),indent=2)); print('Applied. Do not restart until backend code mappings and writers are updated.')
        else:
            with sqlite3.connect(':memory:') as copy: source.backup(copy); print(json.dumps(run(copy),indent=2))
            print('Preview only; source unchanged.')
if __name__=='__main__': main()
