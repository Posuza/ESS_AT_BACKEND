"""Allocate code PKs in the same transaction as their inserts."""
from collections import defaultdict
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
