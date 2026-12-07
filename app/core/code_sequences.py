"""Backend code allocation; legacy SQLite remains supported until its migration."""
import hashlib
import json
import os
from pathlib import Path
from collections import defaultdict
from sqlalchemy import event, inspect, select, update, Table, MetaData, func, false, literal
from fastapi import HTTPException

ENTITY_CODES = {
    "at_shift_template": ("shift_template_code", "sht"),
    "at_schedule_template": ("schedule_template_code", "scht"),
    "at_schedule_template_item": ("schedule_template_item_code", "schti"),
    "at_time_record": ("time_record_code", "tr"),
    "at_time_checkout": ("time_checkout_code", "tc"),
    "at_work_readiness": ("readiness_code", "wr"),
}
SOURCES = {p: [(t,c)] for t,(c,p) in ENTITY_CODES.items()}
SOURCES.update({
    "esl":[("at_emp_shift_log","emp_shift_log_code")],
    "UG":[("at_user_group","group_code"),("at_location_assignment_log","entity_code")],
    "LA":[("at_location_assignment","assignment_code"),("at_location_assignment_log","entity_code")],
    "LL":[("at_location_assignment_log","log_code")],
    "SL":[("at_site_location","location_code")],
})
LOCK_INFO = "ess_code_writer_lock"

def install_mysql_lock_release(engine):
    if engine.dialect.name != "mysql":
        return
    @event.listens_for(engine.pool, "reset")
    def release(connection, record, state):
        name = record.info.pop(LOCK_INFO, None)
        if name and not state.terminate_only:
            try:
                connection.rollback()
                with connection.cursor() as cursor:
                    cursor.execute("SELECT RELEASE_LOCK(%s)", (name,))
                    cursor.fetchone()
            except Exception:
                record.invalidate()
                raise

def mysql_writer_lock(db):
    if db.get_bind().dialect.name != "mysql":
        return
    conn = db.connection()
    if conn.info.get(LOCK_INFO):
        return
    name = "ess:" + hashlib.sha256(str(conn.engine.url.database).encode()).hexdigest()[:48]
    if conn.execute(select(func.get_lock(name,15))).scalar() != 1:
        raise HTTPException(503, "Attendance writer busy; retry")
    conn.info[LOCK_INFO] = name

def legacy_sqlite(db):
    return db.get_bind().dialect.name == "sqlite" and inspect(db.connection()).has_table("at_schedule_code_sequence")

def writer_lock(db):
    if db.get_bind().dialect.name == "mysql":
        mysql_writer_lock(db)
    else:
        table=Table('at_emp_shift_log',MetaData(),autoload_with=db.connection())
        db.execute(update(table).where(false()).values(emp_shift_log_code=table.c.emp_shift_log_code))

def next_number(db,key):
    if legacy_sqlite(db):
        table=Table('at_schedule_code_sequence',MetaData(),autoload_with=db.connection())
        result=db.execute(update(table).where(table.c.sequence_key==key).values(last_no=table.c.last_no))
        if result.rowcount != 1:
            raise HTTPException(409,"Missing code sequence")
        return db.execute(select(table.c.last_no+1).where(table.c.sequence_key==key)).scalar_one()
    writer_lock(db)
    prefix=key+"-" if key.startswith("D") else key
    sources=[("at_emp_shift","emp_shift_code"),("at_emp_shift_log","emp_shift_code")] if key.startswith("D") else SOURCES[key]
    floor=0
    baseline=os.environ.get("ESS_CODE_HIGHWATER_FILE")
    if baseline:
        data=json.loads(Path(baseline).read_text(encoding="utf-8"))
        rows=data["at_site_location_code_sequence"] if key=="SL" else data["at_schedule_code_sequence"]
        floor=int({str(k):v for k,v in rows}.get("1" if key=="SL" else key,0))
    metadata=MetaData()
    for table,column in sources:
        field=Table(table,metadata,autoload_with=db.connection()).c[column]
        for value in db.scalars(select(field).where(func.substr(field,1,len(prefix))==prefix).distinct()):
            suffix=str(value)[len(prefix):]
            if suffix.isascii() and suffix.isdecimal():
                floor=max(floor,int(suffix))
    cache=db.info.setdefault("ess_code_reserved",{})
    n=max(floor,cache.get(key,0))+1
    cache[key]=n
    return n

def install_code_allocation(factory):
    @event.listens_for(factory,"after_transaction_end")
    def clear_reserved(session,transaction):
        if transaction.parent is None:
            session.info.pop("ess_code_reserved",None)
    @event.listens_for(factory,"before_flush")
    def allocate(session,context,instances):
        counts=defaultdict(int)
        for instance in session.new:
            table=inspect(instance).mapper.local_table.name
            if table=="at_site_location" and not legacy_sqlite(session):
                if instance.location_code is not None:
                    raise HTTPException(422,"Site code is allocated by the server")
                instance.location_code=f"SL{next_number(session,'SL'):03d}"
                continue
            if table not in ENTITY_CODES:
                continue
            column,prefix=ENTITY_CODES[table]
            if getattr(instance,column,None) is not None:
                raise HTTPException(422,"Entity codes are allocated by the server")
            if legacy_sqlite(session):
                if not counts[prefix]:
                    counts[prefix]=next_number(session,prefix)
                n=counts[prefix]
                counts[prefix]+=1
            else:
                n=next_number(session,prefix)
            setattr(instance,column,f"{prefix}{n:06d}")
