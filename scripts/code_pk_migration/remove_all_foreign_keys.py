#!/usr/bin/env python3
"""Remove physical SQLite foreign keys, preserving all rows and other schema objects.
Preview by default. Run with backend stopped and DB editors closed.
Existing primary keys, logical reference columns, and code allocators are unchanged.
Unsupported DDL is rejected and the transaction rolled back.
"""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sqlite3


def q(name):
    return '"' + name.replace('"', '""') + '"'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def tables(db):
    return db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()


def fks(db, table):
    return db.execute(f'PRAGMA foreign_key_list({q(table)})').fetchall()


def fk_count(db, table):
    return len({r[0] for r in fks(db, table)})


# This parser accepts the FK clauses in the supplied schema, and rejects unknown
# constructs rather than attempting a lossy generic SQL rewrite.
IDENT = r'(?:"(?:[^"]|"")+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_][A-Za-z_0-9]*)'
COLS = rf'\(\s*{IDENT}(?:\s*,\s*{IDENT})*\s*\)'
REF = rf'\bREFERENCES\s+{IDENT}(?:\s*{COLS})?(?:\s+(?:ON\s+(?:DELETE|UPDATE)\s+(?:SET\s+NULL|SET\s+DEFAULT|CASCADE|RESTRICT|NO\s+ACTION)|MATCH\s+{IDENT}|(?:NOT\s+)?DEFERRABLE(?:\s+INITIALLY\s+(?:DEFERRED|IMMEDIATE))?))*'
REF_END = re.compile(rf'(?:\bCONSTRAINT\s+{IDENT}\s+)?{REF}\s*$', re.I)
TABLE_FK = re.compile(rf'^(?:CONSTRAINT\s+{IDENT}\s+)?FOREIGN\s+KEY\s*{COLS}\s+{REF}\s*$', re.I)


def split_fields(sql):
    start=sql.index('('); last=start+1; i=last; depth=0; quote=None; fields=[]
    while i<len(sql):
        ch=sql[i]
        if quote:
            if ch==quote:
                if quote!=']' and i+1<len(sql) and sql[i+1]==quote:
                    i+=2; continue
                quote=None
        elif ch in ('"', "'", '`', '['): quote=']' if ch=='[' else ch
        elif ch=='(': depth+=1
        elif ch==')':
            if depth==0:
                fields.append(sql[last:i].strip()); return fields,sql[i+1:]
            depth-=1
        elif ch==',' and depth==0:
            fields.append(sql[last:i].strip()); last=i+1
        i+=1
    raise RuntimeError('Unrecognized CREATE TABLE syntax')


def remove_refs(sql, expected):
    fields,tail=split_fields(sql); out=[]; removed=0
    require(not re.search(r'--|/\*',sql),'DDL comments require manual review')
    for field in fields:
        if TABLE_FK.fullmatch(field): removed+=1; continue
        match=REF_END.search(field)
        if match:
            field=field[:match.start()].rstrip(); removed+=1
        require(not re.search(r'\bREFERENCES\b|\bFOREIGN\s+KEY\b',field,re.I),'Unsupported foreign key clause: '+field)
        out.append(field)
    require(removed==expected,f'Expected {expected} constraints, parsed {removed}')
    return ',\n'.join(out),tail


def schema_objects(db):
    return db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE type IN ('index','trigger','view') AND sql IS NOT NULL ORDER BY type,name").fetchall()


def seq_rows(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone(): return []
    return db.execute('SELECT name,seq FROM sqlite_sequence ORDER BY name').fetchall()


def metadata(db,t):
    return db.execute(f'PRAGMA table_xinfo({q(t)})').fetchall(), db.execute(f'PRAGMA index_list({q(t)})').fetchall()


def capture(db):
    report={}
    for t,sql in tables(db):
        meta,indices=metadata(db,t)
        # Supplied tables are ordinary rowid tables. WITHOUT ROWID is handled by PK order.
        without=bool(re.search(r'\bWITHOUT\s+ROWID\b',sql,re.I))
        if without:
            order=', '.join(q(x[1]) for x in sorted((x for x in meta if x[5]),key=lambda x:x[5]))
            query=f'SELECT * FROM {q(t)} ORDER BY {order}'
        else:
            require(not any(x[1].lower() in ('rowid','_rowid_','oid') for x in meta),f'Shadowed rowid in {t}')
            query=f'SELECT rowid,* FROM {q(t)} ORDER BY rowid'
        digest=hashlib.sha256(); count=0
        for row in db.execute(query):
            digest.update(repr(row).encode('utf-8')); digest.update(b'\n'); count+=1
        index_sig=sorted((x[1],x[2],x[3],x[4],tuple(db.execute(f'PRAGMA index_xinfo({q(x[1])})').fetchall())) for x in indices)
        report[t]=(count,digest.hexdigest(),meta,index_sig)
    return report


def run(db):
    require(not db.in_transaction,'Unexpected transaction')
    db.execute('PRAGMA foreign_keys=OFF')
    db.execute('PRAGMA legacy_alter_table=ON')
    db.execute('BEGIN IMMEDIATE')
    try:
        require(db.execute('PRAGMA integrity_check').fetchall()==[('ok',)],'Original integrity check failed')
        violations=db.execute('PRAGMA foreign_key_check').fetchall()
        require(not violations,f'Existing foreign-key violations: {len(violations)}. Repair before removal.')
        original=tables(db); target={t:fk_count(db,t) for t,_ in original if fk_count(db,t)}
        before=capture(db); objects=schema_objects(db); sequences=seq_rows(db)
        definitions={t:remove_refs(sql,target[t]) for t,sql in original if t in target}
        if target:
            # Temporarily remove dependent views and triggers so table renames
            # cannot rewrite their definitions or fire business logic during copy.
            for typ,name,_,_ in objects:
                if typ in ('view','trigger'): db.execute(f'DROP {typ.upper()} {q(name)}')
            for t,sql in original:
                if t not in target: continue
                fields,tail=definitions[t]; temp='__fk_free_'+t
                require(not db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(temp,)).fetchone(),f'Temporary table exists: {temp}')
                db.execute(f'CREATE TABLE {q(temp)} ({fields}){tail}')
                require(not fks(db,temp),f'Foreign keys remain in {temp}')
                cols=[x[1] for x in before[t][2] if x[6]==0]
                without=bool(re.search(r'\bWITHOUT\s+ROWID\b',sql,re.I))
                keys=', '.join((["rowid"] if not without else [])+[q(c) for c in cols])
                db.execute(f'INSERT INTO {q(temp)} ({keys}) SELECT {keys} FROM {q(t)}')
                db.execute(f'DROP TABLE {q(t)}')
                db.execute(f'ALTER TABLE {q(temp)} RENAME TO {q(t)}')
            for typ,name,t,sql in objects:
                if typ=='index' and t in target: db.execute(sql)
            for typ in ('view','trigger'):
                for kind,name,t,sql in objects:
                    if kind==typ: db.execute(sql)
            # AUTOINCREMENT high-water marks must survive, even after deletions.
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
                db.execute('DELETE FROM sqlite_sequence')
                db.executemany('INSERT INTO sqlite_sequence(name,seq) VALUES (?,?)',sequences)
        require(all(not fks(db,t) for t,_ in tables(db)),'Physical FK constraints remain')
        require(before==capture(db),'Rows, column metadata, or index definitions changed unexpectedly')
        require(objects==schema_objects(db),'Index, view or trigger definitions changed')
        require(sequences==seq_rows(db),'AUTOINCREMENT counters changed')
        require(db.execute('PRAGMA integrity_check').fetchall()==[('ok',)],'Final integrity check failed')
        result={'application_tables':len(original),'tables_rebuilt':len(target),'foreign_keys_removed':sum(target.values()),'foreign_keys_remaining':0,'affected_tables':target,'rows_preserved':sum(r[0] for r in before.values()),'explicit_indexes_preserved':sum(x[0]=='index' for x in objects),'triggers_preserved':sum(x[0]=='trigger' for x in objects),'views_preserved':sum(x[0]=='view' for x in objects),'integrity_check':'ok'}
        db.commit(); return result
    except BaseException:
        db.rollback(); raise
    finally:
        db.execute('PRAGMA legacy_alter_table=OFF'); db.execute('PRAGMA foreign_keys=ON')


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--db',required=True,type=Path); p.add_argument('--apply',action='store_true'); args=p.parse_args()
    path=args.db.expanduser().resolve(); require(path.is_file(),f'Database not found: {path}')
    print('Database:',path,flush=True)
    if args.apply:
        backup=path.with_name(path.name+'.before_fk_removal_'+dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.bak')
        with sqlite3.connect(path,timeout=10) as db:
            with sqlite3.connect(backup) as out: db.backup(out)
            print('Database backup:',backup,flush=True)
            print(json.dumps(run(db),indent=2)); print('Migration complete.')
    else:
        with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(':memory:') as db:
            src.backup(db); print(json.dumps(run(db),indent=2))
        print('Preview only: source unchanged.')

if __name__=='__main__':
    main()
