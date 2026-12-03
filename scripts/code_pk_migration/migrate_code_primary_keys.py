#!/usr/bin/env python3
"""Build a code-primary-key SQLite candidate, without replacing the live database.
Preview by default. Run with backend stopped and DBeaver closed. Backend needs
matching ORM and service changes before using the candidate.
"""
import argparse, datetime as dt, json, re, sqlite3
from pathlib import Path
import cleanup_schedule_code_columns as cleanup
import remove_all_foreign_keys as nofk

q=nofk.q
require=nofk.require
SEQ='at_schedule_code_sequence'
# (old integer PK, new code PK, sequence prefix, pre-existing code column)
ENT={
 'at_shifts':('shift_id','shift_code','sh','shift_code'),
 'at_shift_template':('template_id','shift_template_code','sht','shift_template_code'),
 'at_schedule':('schedule_id','schedule_code','sch','schedule_code'),
 'at_schedule_template':('design_id','schedule_template_code','scht','schedule_template_code'),
 'at_schedule_template_item':('design_item_id','schedule_template_item_code','schti','schedule_template_item_code'),
 'at_schedule_item':('schedule_item_id','schedule_item_code','schi',None),
 'at_schedule_member':('membership_id','schedule_member_code','schm',None),
 'at_schedule_day':('schedule_day_id','day_code',None,'day_code'),
 'at_schedule_day_item':('session_id','day_item_code',None,'day_item_code'),
 'at_schedule_day_log':('log_id','day_log_code','schdl',None),
 'at_schedule_day_item_log':('log_id','day_item_log_code','schil',None),
 'at_time_record':('time_record_id','time_record_code','tr',None),
 'at_time_checkout':('id','time_checkout_code','tc',None),
 'at_work_readiness':('readiness_id','readiness_code','wr',None),
 'at_assignment':('assignment_id','assignment_code','as',None),
 'at_assignment_change':('checkpoint_assignment_change_id','assignment_change_code','asc',None),
}
# explicit code relationships, including the few references outside attendance.
R={
 'at_shifts':{'template_id':('shift_template_code','at_shift_template')},
 'at_schedule':{'source_design_id':('source_schedule_template_code','at_schedule_template')},
 'at_schedule_template':{'legacy_schedule_id':('source_schedule_code','at_schedule')},
 'at_schedule_template_item':{'design_id':('schedule_template_code','at_schedule_template')},
 'at_schedule_item':{'schedule_id':('schedule_code','at_schedule'),'shift_id':('shift_code','at_shifts'),'supersedes_item_id':('previous_schedule_item_code','at_schedule_item')},
 'at_schedule_member':{'schedule_id':('schedule_code','at_schedule')},
 'at_schedule_rolling_rule':{'schedule_id':('schedule_code','at_schedule')},
 'at_schedule_day_item':{'schedule_id':('schedule_code','at_schedule'),'membership_id':('schedule_member_code','at_schedule_member'),'schedule_item_id':('schedule_item_code','at_schedule_item'),'shift_id':('shift_code','at_shifts'),'supersedes_session_id':('previous_day_item_code','at_schedule_day_item'),'schedule_day_id':('day_code','at_schedule_day')},
 'at_schedule_day_log':{'schedule_day_id':('day_code','at_schedule_day')},
 'at_schedule_day_item_log':{'schedule_day_id':('day_code','at_schedule_day'),'session_id':('day_item_code','at_schedule_day_item'),'previous_session_id':('previous_day_item_code','at_schedule_day_item')},
 'at_time_record':{'shift_id':('shift_code','at_shifts'),'planned_schedule_id':('planned_schedule_code','at_schedule'),'planned_schedule_item_id':('planned_schedule_item_code','at_schedule_item'),'schedule_session_id':('day_item_code','at_schedule_day_item')},
 'at_time_checkout':{'time_record_id':('time_record_code','at_time_record')},
 'at_work_readiness':{'schedule_session_id':('day_item_code','at_schedule_day_item')},
 'at_assignment':{'schedule_item_id':('schedule_item_code','at_schedule_item'),'time_record_id':('time_record_code','at_time_record'),'parent_assignment_id':('parent_assignment_code','at_assignment')},
 'at_assignment_change':{'assignment_id':('assignment_code','at_assignment')},
 'employees':{'shift_id':('shift_code','at_shifts')},
 'position_change_logs':{'from_shift':('from_shift_code','at_shifts'),'to_shift':('to_shift_code','at_shifts')},
 'route_change_logs':{'from_shift':('from_shift_code','at_shifts'),'to_shift':('to_shift_code','at_shifts')},
}
TITLES={'at_shift_template':{'template_name':'shift_template_name'},'at_schedule_template':{'design_name':'schedule_template_name'},'at_schedule_day_item':{'session_version':'version','session_status':'status'}}
TABLE_NAMES={'at_shifts':'at_shift','at_assignment_change':'at_assignment_change_log'}
# Unknown historical rule references are not guessed; keep their original columns.
UNKNOWN={'at_time_record':['planned_schedule_assign_id','planned_override_id'],'at_assignment':['schedule_rule_set_id','schedule_rule_id','schedule_rule_run_id','schedule_rule_closed_run_id']}

def cols(db,t):return [x[1] for x in db.execute(f'PRAGMA table_xinfo({q(t)})')]
def replace_word(sql,old,new):return re.sub(r'(?<![\w])'+re.escape(old)+r'(?![\w])',new,sql,flags=re.I)
def field_name(field):
 m=re.match(r'\s*(?:"([^"]+)"|`([^`]+)`|\[([^\]]+)\]|([A-Za-z_]\w*))',field)
 return next((x for x in m.groups() if x is not None),'') if m else ''
def type_to_text(field,name,pk=False):
 # Only apply to known integer or text columns. Constraints follow the type.
 pattern=r'^(\s*(?:"'+re.escape(name)+r'"|'+re.escape(name)+r')\s+)(?:INTEGER\b|INT\b|TEXT\b|VARCHAR\s*\(\s*\d+\s*\))'
 field,n=re.subn(pattern,r'\1TEXT',field,count=1,flags=re.I);require(n==1,'Unsupported column type: '+field)
 field=re.sub(r'\bAUTOINCREMENT\b','',field,flags=re.I)
 if pk and not re.search(r'\bNOT\s+NULL\b',field,re.I): field+=' NOT NULL'
 return field

def add_guard(db,t,c,prefix):
 # Backend must supply the next code in the INSERT, inside BEGIN IMMEDIATE.
 n=f"CAST(substr(NEW.{q(c)},{len(prefix)+1}) AS INTEGER)"
 last=f"(SELECT last_no FROM {SEQ} WHERE sequence_key='{prefix}')"
 expected=f"'{prefix}'||printf('%06d',{last}+1)"
 db.execute(f'''CREATE TRIGGER {q('code_'+t+'_insert')} BEFORE INSERT ON {q(t)}
 WHEN {last} IS NULL OR NEW.{q(c)} IS NOT ({expected})
 BEGIN SELECT RAISE(ABORT,'Invalid or stale entity code'); END''')
 db.execute(f'''CREATE TRIGGER {q('code_'+t+'_advance')} AFTER INSERT ON {q(t)}
 BEGIN UPDATE {SEQ} SET last_no={n} WHERE sequence_key='{prefix}'; END''')

def immutable(db,t,c):
 db.execute(f'''CREATE TRIGGER {q('code_'+t+'_immutable')} BEFORE UPDATE OF {q(c)} ON {q(t)}
 WHEN NEW.{q(c)} IS NOT OLD.{q(c)} BEGIN SELECT RAISE(ABORT,'Entity code cannot change'); END''')

def migrate(db):
 # Capture historical display codes before redundant columns are removed.
 aliases={}
 for t,pk,old,new,p,legacy in cleanup.SPECS:
  if legacy:
   available=cols(db,t)
   oldcol=('legacy_'+legacy if 'legacy_'+legacy in available else legacy if old in available else None)
   if oldcol:
    aliases[t]={str(k):v for k,v in db.execute(f'SELECT {q(pk)}, {q(oldcol)} FROM {q(t)}')}
 # Work on a disposable database, normalize both pre-cleanup and post-cleanup inputs.
 cleanup.run(db); nofk.run(db)
 db.execute('PRAGMA foreign_keys=OFF');db.execute('PRAGMA legacy_alter_table=OFF');db.execute('BEGIN IMMEDIATE')
 try:
  names={x[0] for x in nofk.tables(db)}
  require(not (set(TABLE_NAMES.values()) & names),'Already migrated or conflicting table names')
  initial_counts={t:db.execute(f'SELECT count(*) FROM {q(t)}').fetchone()[0] for t in names}
  maps={}; missing=[]; sequences=dict(db.execute(f'SELECT sequence_key,last_no FROM {SEQ}')); old_auto=dict(nofk.seq_rows(db))
  for t,(old,new,p,existing) in ENT.items():
   require(old in cols(db,t),f'Missing old primary key {t}.{old}')
   pairs=db.execute(f'SELECT {q(old)}'+(f', {q(existing)}' if existing else '')+f' FROM {q(t)}').fetchall()
   mapping={row[0]:(row[1] if existing else f'{p}{row[0]:06d}') for row in pairs}
   require(all(isinstance(k,int) and k>0 and isinstance(v,str) and v for k,v in mapping.items()),f'Invalid source identities in {t}')
   require(len(set(mapping.values()))==len(mapping),f'{t}: multiple revisions share a code. Separate historical versions before migration; no rows deleted.')
   maps[t]=mapping
   if p:
    floor=max([int(v[len(p):]) for v in mapping.values()]+[sequences.get(p,0),old_auto.get(t,0)])
    sequences[p]=floor
  versions=dict(db.execute('SELECT session_id,session_version FROM at_schedule_day_item'))
  # Single current record architecture. Do not collapse historical versions on a newer DB.
  require(not db.execute('SELECT 1 FROM at_schedule_day_item WHERE is_current=0 OR supersedes_session_id IS NOT NULL').fetchone(),'Historical revision rows exist; explicit archive migration required.')
  for t,fields in UNKNOWN.items():
   for c in fields:
    require(not db.execute(f'SELECT 1 FROM {q(t)} WHERE {q(c)} IS NOT NULL').fetchone(),f'{t}.{c} has live data; mapping is not known')
  require(initial_counts['at_assignment']==0,'Assignment parent sentinel keys need a business-specific migration for nonempty assignments.')
  def lookup(t,c,target,value):
   if value is None:return None
   if value in maps[target]:return maps[target][value]
   if t=='at_schedule_template' and c=='legacy_schedule_id':
    missing.append({'table':t,'column':c,'old_reference':value,'resolution':'NULL source_schedule_code; original value preserved in source and mapping report'})
    return None
   raise RuntimeError(f'Unmapped reference {t}.{c}={value!r} -> {target}')
  # Preserve all source rows in memory for exact transformation and comparison.
  touched=set(ENT)|set(R)|set(TITLES)
  source={}
  for t in touched:
   col=[x[1] for x in db.execute(f'PRAGMA table_xinfo({q(t)})') if x[6]==0]
   source[t]=[dict(zip(col,row)) for row in db.execute(f'SELECT {", ".join(map(q,col))} FROM {q(t)}')]
  # Old allocators depend on integer rowids. Replace them, not just rename them.
  for n,t,sql in db.execute("SELECT name,tbl_name,sql FROM sqlite_master WHERE type='trigger'").fetchall():
   if t in touched and n.startswith('pc_'):db.execute(f'DROP TRIGGER {q(n)}')
  # Rename snapshot labels before introducing canonical live references.
  for c in ['shift_code','schedule_code']:
   db.execute(f'ALTER TABLE at_schedule_day_item RENAME COLUMN {c} TO {c}_snapshot')
  for t,(old,new,p,existing) in ENT.items():
   if existing:
    # Use a temporary name for the old code column: old integer PK will take canonical name.
    db.execute(f'ALTER TABLE {q(t)} RENAME COLUMN {q(existing)} TO __old_public_code')
   db.execute(f'ALTER TABLE {q(t)} RENAME COLUMN {q(old)} TO {q(new)}')
  for t,fields in R.items():
   for old,(new,target) in fields.items():db.execute(f'ALTER TABLE {q(t)} RENAME COLUMN {q(old)} TO {q(new)}')
  for t,fields in TITLES.items():
   for old,new in fields.items():db.execute(f'ALTER TABLE {q(t)} RENAME COLUMN {q(old)} TO {q(new)}')
  # Rename tables using SQLite so all retained indexes/triggers are rewritten correctly.
  for old,new in TABLE_NAMES.items():db.execute(f'ALTER TABLE {q(old)} RENAME TO {q(new)}')
  objects=nofk.schema_objects(db)
  # Drop old public-code indexes, duplicate version indexes, and current-day guard
  # (PK now guarantees uniqueness). Preserve all other constraints and indexes.
  discard={n for typ,n,t,sql in objects if ('__old_public_code' in sql or (typ=='index' and n in ('pc_day_item_current','pc_day_item_version')))}
  for typ,n,t,sql in objects:
   if typ in ('trigger','view') or n in discard:db.execute(f'DROP {typ.upper()} {q(n)}')
  # JSON rule references are live generation input, not historical snapshots.
  def json_rules(value):
   def rec(x):
    if isinstance(x,list):return [rec(v) for v in x]
    if isinstance(x,dict):return {('shift_code' if k=='shift_id' else k):(lookup('JSON rule',k,'at_shifts',v) if k=='shift_id' else rec(v)) for k,v in x.items()}
    return x
   return json.dumps(rec(json.loads(value)),ensure_ascii=False,separators=(',',':'))
  reports={}
  for t in sorted(touched):
   name=TABLE_NAMES.get(t,t); sql=db.execute('SELECT sql FROM sqlite_master WHERE name=?',(name,)).fetchone()[0]
   fields,tail=nofk.split_fields(sql);out=[]; pk=ENT[t][1] if t in ENT else ('schedule_code' if t=='at_schedule_rolling_rule' else None)
   refcols={new for new,target in R.get(t,{}).values()}; textcols=refcols|({pk} if pk else set())
   for f in fields:
    fn=field_name(f)
    if fn=='__old_public_code':continue
    require('__old_public_code' not in f,f'Unexpected legacy-code constraint {name}: {f}')
    if fn in textcols:f=type_to_text(f,fn,fn==pk)
    out.append(f)
   if t in ('at_time_record','at_work_readiness'):out.append('day_item_version INTEGER')
   # old FK columns for missing subsystems are all NULL; preserve them as opaque references.
   # Sort physical columns: code PK, logical references, name, then remaining fields/constraints.
   if pk:
    idx=next(i for i,f in enumerate(out) if field_name(f)==pk);out.insert(0,out.pop(idx))
   temp='__new_'+name
   db.execute(f'CREATE TABLE {q(temp)} ('+',\n'.join(out)+')'+tail)
   newcols=[x[1] for x in db.execute(f'PRAGMA table_xinfo({q(temp)})') if x[6]==0]
   transformed=[]
   for row in source[t]:
    r=row.copy()
    if t=='at_schedule_day_item':
     for c in ['shift_code','schedule_code']:r[c+'_snapshot']=r.pop(c)
    if t in ENT:
     old,new,p,existing=ENT[t];ident=r.pop(old)
     if existing:r.pop(existing,None)
     r[new]=maps[t][ident]
    if t in ('at_time_record','at_work_readiness'):
     sid=r['schedule_session_id'];r['day_item_version']=versions.get(sid) if sid is not None else None
    for old,(new,target) in R.get(t,{}).items():
     before_missing=len(missing)
     r[new]=lookup(t,old,target,r.pop(old))
     if len(missing)>before_missing:missing[-1]['owner_code']=r.get(ENT[t][1]) if t in ENT else None
    for old,new in TITLES.get(t,{}).items():r[new]=r.pop(old)
    for c in ({'at_schedule_template_item':['rule'],'at_schedule_rolling_rule':['weekly_json','overrides_json']}.get(t,[])):r[c]=json_rules(r[c])
    require(set(r)==set(newcols),f'Column mapping mismatch {t}: {set(r)^set(newcols)}')
    transformed.append(tuple(r[c] for c in newcols))
   db.executemany(f'INSERT INTO {q(temp)} ('+', '.join(map(q,newcols))+') VALUES ('+','.join('?' for _ in newcols)+')',transformed)
   actual=db.execute('SELECT '+', '.join(map(q,newcols))+f' FROM {q(temp)}').fetchall()
   require(sorted(actual,key=repr)==sorted(transformed,key=repr),f'Value mismatch: {t}')
   db.execute(f'DROP TABLE {q(name)}');db.execute(f'ALTER TABLE {q(temp)} RENAME TO {q(name)}')
   reports[name]={'rows':len(actual),'primary_key':pk,'converted_reference_columns':sorted(refcols)}
  # Recreate retained indexes/triggers/views exactly as SQLite rewrote them.
  rebuilt={TABLE_NAMES.get(t,t) for t in touched}
  for typ,n,t,sql in objects:
   if n in discard:continue
   if typ=='index' and t in rebuilt:db.execute(sql)
  for typ,n,t,sql in objects:
   if typ in ('trigger','view') and n not in discard:db.execute(sql)
  for key,last in sequences.items():
   if db.execute(f'SELECT 1 FROM {SEQ} WHERE sequence_key=?',(key,)).fetchone():
    db.execute(f'UPDATE {SEQ} SET last_no=MAX(last_no,?) WHERE sequence_key=?',(last,key))
   else:db.execute(f'INSERT INTO {SEQ}(sequence_key,last_no) VALUES(?,?)',(key,last))
  for t,(old,c,p,existing) in ENT.items():
   name=TABLE_NAMES.get(t,t);immutable(db,name,c)
   if p:add_guard(db,name,c,p)
  db.execute('''CREATE TRIGGER code_day_identity_insert BEFORE INSERT ON at_schedule_day
   WHEN NEW.day_code IS NOT ('D'||NEW.employee_code||strftime('%d%m%Y',NEW.work_date))
   OR date(NEW.work_date,'+0 days') IS NOT NEW.work_date
   BEGIN SELECT RAISE(ABORT,'Invalid day code'); END''')
  db.execute(f'''CREATE TRIGGER code_day_sequence AFTER INSERT ON at_schedule_day BEGIN
    INSERT INTO {SEQ}(sequence_key,last_no) VALUES(NEW.day_code,0); END''')
  db.execute('''CREATE TRIGGER code_day_identity_update BEFORE UPDATE OF employee_code,work_date ON at_schedule_day
   WHEN NEW.employee_code IS NOT OLD.employee_code OR NEW.work_date IS NOT OLD.work_date
   BEGIN SELECT RAISE(ABORT,'Day identity cannot change'); END''')
  db.execute(f'''CREATE TRIGGER code_day_item_insert BEFORE INSERT ON at_schedule_day_item
   WHEN NEW.day_item_code IS NOT (NEW.day_code||'-'||((SELECT last_no FROM {SEQ} WHERE sequence_key=NEW.day_code)+1))
   OR NEW.version!=1 BEGIN SELECT RAISE(ABORT,'Invalid day item sequence'); END''')
  db.execute(f'''CREATE TRIGGER code_day_item_advance AFTER INSERT ON at_schedule_day_item BEGIN
    UPDATE {SEQ} SET last_no=last_no+1 WHERE sequence_key=NEW.day_code; END''')
  for t in ['at_schedule_day','at_schedule_day_item','at_schedule_day_log','at_schedule_day_item_log']:
   db.execute(f'''CREATE TRIGGER {q('code_'+t+'_keep_history')} BEFORE DELETE ON {q(t)} BEGIN SELECT RAISE(ABORT,'Schedule history cannot be deleted'); END''')
  # Index logical reference columns for backend lookups.
  for t,fields in R.items():
   name=TABLE_NAMES.get(t,t)
   for c,target in fields.values():
    indexes=db.execute(f'PRAGMA index_list({q(name)})').fetchall()
    if not any((lambda info: bool(info) and info[0][2]==c)(db.execute(f'PRAGMA index_info({q(idx[1])})').fetchall()) and not idx[4] for idx in indexes):
     db.execute(f'CREATE INDEX {q("ix_code_ref_"+name+"_"+c)} ON {q(name)} ({q(c)})')
  # Check relational values, PK declarations, all counts and physical FKs.
  for t,fields in R.items():
   name=TABLE_NAMES.get(t,t)
   for _,(c,target) in fields.items():
    target_name=TABLE_NAMES.get(target,target);pk=ENT[target][1]
    require(not db.execute(f'SELECT 1 FROM {q(name)} a WHERE a.{q(c)} IS NOT NULL AND NOT EXISTS(SELECT 1 FROM {q(target_name)} b WHERE b.{q(pk)}=a.{q(c)}) LIMIT 1').fetchone(),f'Orphan {name}.{c}')
  for t,(old,c,p,existing) in ENT.items():
   name=TABLE_NAMES.get(t,t);meta=db.execute(f'PRAGMA table_info({q(name)})').fetchall()
   require([(r[1],r[2].upper()) for r in meta if r[5]]==[(c,'TEXT')],f'Invalid new PK {name}')
  for t,n in initial_counts.items():
   if t==SEQ:continue
   require(db.execute(f'SELECT count(*) FROM {q(TABLE_NAMES.get(t,t))}').fetchone()[0]==n,f'Row count changed in {t}')
  require(all(not nofk.fks(db,t) for t,_ in nofk.tables(db)),'Foreign keys remain')
  require(db.execute('PRAGMA integrity_check').fetchall()==[('ok',)],'Integrity check failed')
  db.commit()
  return {'tables':reports,'old_to_new_codes':maps,'original_display_codes_by_old_id':aliases,'unresolved_optional_legacy_references':missing,'foreign_keys_remaining':0,'integrity_check':'ok','note':'Historical JSON and action logs remain as recorded. Use mapping report to resolve original IDs. Unrelated master data and site-location IDs unchanged.'}
 except BaseException:db.rollback();raise

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',required=True,type=Path);p.add_argument('--apply',action='store_true');p.add_argument('--output',type=Path);a=p.parse_args()
 src=a.db.expanduser().resolve();require(src.is_file(),f'Missing DB {src}');print('Source:',src,flush=True)
 out=(a.output or src.with_name(src.stem+'_code_pk.db')).expanduser().resolve(); report=out.with_suffix('.mapping.json')
 if a.apply:require(out!=src and not out.exists() and not report.exists(),'Output/mapping already exists or is the live database')
 with sqlite3.connect(src.as_uri()+'?mode=ro',uri=True) as source,sqlite3.connect(':memory:') as db:
  source.backup(db);result=migrate(db)
  brief={k:v for k,v in result.items() if k not in ('old_to_new_codes','original_display_codes_by_old_id')}
  print(json.dumps(brief,indent=2,ensure_ascii=False))
  if a.apply:
   try:
    with sqlite3.connect(out) as target:db.backup(target)
    report.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
   except BaseException:
    out.unlink(missing_ok=True);report.unlink(missing_ok=True);raise
   print('Candidate:',out);print('ID mapping:',report)
  else:print('Preview only.')
 print('Original database unchanged. Do not switch backend to candidate until code-PK ORM and service migration is ready.')
if __name__=='__main__':main()
