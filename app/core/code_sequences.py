"""Allocate code PKs in the same transaction as their inserts."""
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
from sqlalchemy import event, inspect, text
from fastapi import HTTPException

ENTITY_CODES = {
    "at_shift": ("shift_code", "sh"), "at_shift_template": ("shift_template_code", "sht"),
    "at_schedule": ("schedule_code", "sch"), "at_schedule_template": ("schedule_template_code", "scht"),
    "at_schedule_template_item": ("schedule_template_item_code", "schti"),
    "at_schedule_item": ("schedule_item_code", "schi"), "at_schedule_member": ("schedule_member_code", "schm"),
    "at_schedule_day_log": ("day_log_code", "schdl"), "at_schedule_day_item_log": ("day_item_log_code", "schil"),
    "at_time_record": ("time_record_code", "tr"), "at_time_checkout": ("time_checkout_code", "tc"),
    "at_work_readiness": ("readiness_code", "wr"), "at_assignment": ("assignment_code", "as"),
    "at_assignment_change_log": ("assignment_change_code", "asc"),
}

# MySQL uses one database-scoped writer lock, held until the connection
# returns to the pool AFTER commit/rollback. SQLite retains its old triggers.
LOCK_INFO = "ess_code_writer_lock"

def install_mysql_lock_release(engine):
    if engine.dialect.name != "mysql":
        return
    @event.listens_for(engine.pool, "reset")
    def release(connection, record, state):
        name = record.info.pop(LOCK_INFO, None)
        if name and not state.terminate_only:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT RELEASE_LOCK(%s)", (name,))
                    cursor.fetchone()
            except Exception:
                record.invalidate()
                raise

def mysql_writer_lock(db):
    conn = db.connection()
    if conn.info.get(LOCK_INFO):
        return
    name = "ess:" + hashlib.sha256(str(conn.engine.url.database).encode()).hexdigest()[:48]
    if conn.execute(text("SELECT GET_LOCK(:name, 15)"), {"name": name}).scalar() != 1:
        raise HTTPException(503, "Attendance writer busy; retry")
    conn.info[LOCK_INFO] = name

MYSQL_CODES = {prefix: [(table, column)] for table, (column, prefix) in ENTITY_CODES.items()}
MYSQL_CODES.update({
    "esl": [("at_emp_shift_log", "emp_shift_log_code")],
    "UG": [("at_user_group", "group_code"), ("at_location_assignment_log", "entity_code")],
    "LA": [("at_location_assignment", "assignment_code"), ("at_location_assignment_log", "entity_code")],
    "LL": [("at_location_assignment_log", "log_code")],
    "SL": [("at_site_location", "location_code")],
})

def mysql_next_number(db, key):
    mysql_writer_lock(db)
    prefix = key + "-" if key.startswith("D") else key
    sources = [("at_emp_shift", "emp_shift_code"), ("at_emp_shift_log", "emp_shift_code")] if key.startswith("D") else MYSQL_CODES[key]
    # Optional immutable migration baseline prevents reusing pre-migration gaps.
    baseline = os.environ.get("ESS_CODE_HIGHWATER_FILE")
    floor = 0
    if baseline:
        data = json.loads(Path(baseline).read_text(encoding="utf-8"))
        if key == "SL":
            floor = int(dict(data["at_site_location_code_sequence"]).get(1, 0))
        else:
            floor = int(dict(data["at_schedule_code_sequence"]).get(key, 0))
    for table, column in sources:
        sql = f"SELECT MAX(CAST(SUBSTRING({column}, :start) AS UNSIGNED)) FROM {table} WHERE LEFT({column}, :length)=:prefix AND SUBSTRING({column}, :start) REGEXP '^[0-9]+
    if db.get_bind().dialect.name == "mysql":
        return mysql_next_number(db, key)
    # The no-op update obtains the writer lock before reading the counter.
    # SQLite serializes writers; the INSERT trigger advances the counter.
    result = db.execute(text("UPDATE at_schedule_code_sequence SET last_no=last_no WHERE sequence_key=:key"), {"key":key})
    if result.rowcount != 1:
        raise HTTPException(409, "Missing code sequence")
    return db.execute(text("SELECT last_no+1 FROM at_schedule_code_sequence WHERE sequence_key=:key"), {"key":key}).scalar_one()


def install_code_allocation(factory):
    @event.listens_for(factory, "after_transaction_end")
    def clear_reserved(session, transaction):
        if transaction.parent is None:
            session.info.pop("ess_code_reserved", None)

    @event.listens_for(factory, "before_flush")
    def allocate(session, context, instances):
        counts = defaultdict(int)
        for instance in session.new:
            table = inspect(instance).mapper.local_table.name
            if table == "at_site_location" and session.get_bind().dialect.name == "mysql":
                if instance.location_code is not None:
                    raise HTTPException(422, "Site code is allocated by the server")
                instance.location_code = f"SL{next_number(session, 'SL'):03d}"
                continue
            if table not in ENTITY_CODES:
                continue
            column, prefix = ENTITY_CODES[table]
            if getattr(instance, column, None) is not None:
                raise HTTPException(422, "Entity codes are allocated by the server")
            if session.get_bind().dialect.name == "mysql":
                setattr(instance, column, f"{prefix}{next_number(session, prefix):06d}")
                continue
            if not counts[prefix]:
                counts[prefix] = next_number(session, prefix)
            n = counts[prefix]
            setattr(instance, column, f"{prefix}{n:06d}")
            counts[prefix] += 1
"
        value = db.execute(text(sql), {"start": len(prefix)+1, "length": len(prefix), "prefix": prefix}).scalar()
        floor = max(floor, int(value or 0))
    # Reserve numbers for multiple pending ORM objects in one transaction.
    cached = db.info.setdefault("ess_code_reserved", {})
    n = max(floor, cached.get(key, 0)) + 1
    cached[key] = n
    return n

def next_number(db, key):
    if db.get_bind().dialect.name == "mysql":
        # MySQL schema must not have triggers that advance these counters.
        result = db.execute(text("UPDATE at_schedule_code_sequence SET last_no=last_no+1 WHERE sequence_key=:key"), {"key": key})
        if result.rowcount != 1:
            raise HTTPException(409, "Missing code sequence")
        return db.execute(text("SELECT last_no FROM at_schedule_code_sequence WHERE sequence_key=:key FOR UPDATE"), {"key": key}).scalar_one()
    # The no-op update obtains the writer lock before reading the counter.
    # SQLite serializes writers; the INSERT trigger advances the counter.
    result = db.execute(text("UPDATE at_schedule_code_sequence SET last_no=last_no WHERE sequence_key=:key"), {"key":key})
    if result.rowcount != 1:
        raise HTTPException(409, "Missing code sequence")
    return db.execute(text("SELECT last_no+1 FROM at_schedule_code_sequence WHERE sequence_key=:key"), {"key":key}).scalar_one()


def install_code_allocation(factory):
    @event.listens_for(factory, "before_flush")
    def allocate(session, context, instances):
        counts = defaultdict(int)
        for instance in session.new:
            table = inspect(instance).mapper.local_table.name
            if table not in ENTITY_CODES:
                continue
            column, prefix = ENTITY_CODES[table]
            if getattr(instance, column, None) is not None:
                raise HTTPException(422, "Entity codes are allocated by the server")
            if session.get_bind().dialect.name == "mysql":
                setattr(instance, column, f"{prefix}{next_number(session, prefix):06d}")
                continue
            if not counts[prefix]:
                counts[prefix] = next_number(session, prefix)
            n = counts[prefix]
            setattr(instance, column, f"{prefix}{n:06d}")
            counts[prefix] += 1
