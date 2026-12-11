"""Shared backend code allocation for SQLite and MySQL."""
import hashlib
import json
import os
from pathlib import Path
from app.core.table_registry import get_table
from sqlalchemy import event, inspect, select, update, Table, MetaData, func, false, literal
from fastapi import HTTPException

ENTITY_CODES = {
    "at_shift_template": ("shift_template_code", "st"),
    "at_schedule_template": ("schedule_template_code", "sct"),
    "at_schedule_template_item": ("schedule_template_item_code", "sti"),
    "at_time_record": ("time_record_code", "tr"),
    "at_time_checkout": ("time_checkout_code", "tc"),
    "at_work_readiness": ("readiness_code", "wr"),
}
SOURCES = {p: [(t,c)] for t,(c,p) in ENTITY_CODES.items()}
SOURCES.update({
    "esl":[("at_emp_shift_log","emp_shift_log_code")],
    "UG":[("at_user_group","group_code"),("at_location_assignment_log","entity_code")],
    "LA":[("at_location_assignment","assignment_code"),("at_location_assignment_log","entity_code")],
    "UL":[("at_unassigned_location","unassigned_location_code"),("at_location_assignment_log","entity_code")],
    "LL":[("at_location_assignment_log","log_code")],
    "SL":[("at_site_location","location_code")],
})
LEGACY_PREFIXES = {"st": "sht", "sct": "scht", "sti": "schti"}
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

def writer_lock(db):
    if db.get_bind().dialect.name == "mysql":
        mysql_writer_lock(db)
    elif db.get_bind().dialect.name == "sqlite":
        # SQLite needs a writer reservation, not an unrelated audit-table write.
        # Under sqlite3's legacy transaction mode, preceding SELECTs do not
        # start a physical transaction. If a transaction is already open,
        # SQLite itself arbitrates the subsequent write upgrade.
        conn = db.connection()
        if not conn.connection.driver_connection.in_transaction:
            conn.exec_driver_sql("BEGIN IMMEDIATE")

def next_number(db,key):
    writer_lock(db)
    prefix=key+"-" if key.startswith("D") else key
    sources=[("at_emp_shift","emp_shift_code"),("at_emp_shift_log","emp_shift_code")] if key.startswith("D") else SOURCES[key]
    floor=0
    baseline=os.environ.get("ESS_CODE_HIGHWATER_FILE")
    if baseline:
        data=json.loads(Path(baseline).read_text(encoding="utf-8"))
        rows=data["at_site_location_code_sequence"] if key=="SL" else data["at_schedule_code_sequence"]
        baseline_values = {str(k): v for k, v in rows}
        floor = max(int(baseline_values.get("1" if key=="SL" else key, 0)), int(baseline_values.get(LEGACY_PREFIXES.get(key, key), 0)))
    prefixes = (prefix, LEGACY_PREFIXES[key]) if key in LEGACY_PREFIXES else (prefix,)
    for table,column in sources:
        field=get_table(db,table).c[column]
        for candidate in prefixes:
            for value in db.scalars(select(field).where(func.substr(field,1,len(candidate))==candidate).distinct()):
                suffix=str(value)[len(candidate):]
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
        for instance in session.new:
            table=inspect(instance).mapper.local_table.name
            if table=="at_site_location":
                if instance.location_code is not None:
                    raise HTTPException(422,"Site code is allocated by the server")
                instance.location_code=f"SL{next_number(session,'SL')}"
                continue
            if table not in ENTITY_CODES:
                continue
            column,prefix=ENTITY_CODES[table]
            if getattr(instance,column,None) is not None:
                raise HTTPException(422,"Entity codes are allocated by the server")
            n=next_number(session,prefix)
            setattr(instance,column,f"{prefix}{n}")
