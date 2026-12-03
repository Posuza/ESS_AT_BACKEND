"""Application-enforced integrity for the removed SQLite foreign keys.

Checks run in the same write transaction, including raw SQL writes made by
scheduling services. No automatic cascade/delete. External database writers
must perform the same validation. Canonical code relationships are checked before commit.
"""
from fastapi import HTTPException
from sqlalchemy import event, text

REFERENCES = (('at_shift', 'shift_template_code', 'at_shift_template', 'shift_template_code'), ('at_schedule', 'source_schedule_template_code', 'at_schedule_template', 'schedule_template_code'), ('at_schedule_template', 'source_schedule_code', 'at_schedule', 'schedule_code'), ('at_schedule_template_item', 'schedule_template_code', 'at_schedule_template', 'schedule_template_code'), ('at_schedule_item', 'schedule_code', 'at_schedule', 'schedule_code'), ('at_schedule_item', 'shift_code', 'at_shift', 'shift_code'), ('at_schedule_item', 'previous_schedule_item_code', 'at_schedule_item', 'schedule_item_code'), ('at_schedule_member', 'schedule_code', 'at_schedule', 'schedule_code'), ('at_schedule_rolling_rule', 'schedule_code', 'at_schedule', 'schedule_code'), ('at_schedule_day_item', 'schedule_code', 'at_schedule', 'schedule_code'), ('at_schedule_day_item', 'schedule_member_code', 'at_schedule_member', 'schedule_member_code'), ('at_schedule_day_item', 'schedule_item_code', 'at_schedule_item', 'schedule_item_code'), ('at_schedule_day_item', 'shift_code', 'at_shift', 'shift_code'), ('at_schedule_day_item', 'previous_day_item_code', 'at_schedule_day_item', 'day_item_code'), ('at_schedule_day_item', 'day_code', 'at_schedule_day', 'day_code'), ('at_schedule_day_log', 'day_code', 'at_schedule_day', 'day_code'), ('at_schedule_day_item_log', 'day_code', 'at_schedule_day', 'day_code'), ('at_schedule_day_item_log', 'day_item_code', 'at_schedule_day_item', 'day_item_code'), ('at_schedule_day_item_log', 'previous_day_item_code', 'at_schedule_day_item', 'day_item_code'), ('at_time_record', 'shift_code', 'at_shift', 'shift_code'), ('at_time_record', 'planned_schedule_code', 'at_schedule', 'schedule_code'), ('at_time_record', 'planned_schedule_item_code', 'at_schedule_item', 'schedule_item_code'), ('at_time_record', 'day_item_code', 'at_schedule_day_item', 'day_item_code'), ('at_time_checkout', 'time_record_code', 'at_time_record', 'time_record_code'), ('at_work_readiness', 'day_item_code', 'at_schedule_day_item', 'day_item_code'), ('at_assignment', 'schedule_item_code', 'at_schedule_item', 'schedule_item_code'), ('at_assignment', 'time_record_code', 'at_time_record', 'time_record_code'), ('at_assignment', 'parent_assignment_code', 'at_assignment', 'assignment_code'), ('at_assignment_change_log', 'assignment_code', 'at_assignment', 'assignment_code'), ('employees', 'shift_code', 'at_shift', 'shift_code'), ('position_change_logs', 'from_shift_code', 'at_shift', 'shift_code'), ('position_change_logs', 'to_shift_code', 'at_shift', 'shift_code'), ('route_change_logs', 'from_shift_code', 'at_shift', 'shift_code'), ('route_change_logs', 'to_shift_code', 'at_shift', 'shift_code'), ('at_schedule_member', 'employee_code', 'employees', 'employee_code'), ('at_schedule_day', 'employee_code', 'employees', 'employee_code'), ('at_schedule_day_item', 'employee_code', 'employees', 'employee_code'))

MATCHES = (('at_schedule_day_item', 'day_code', 'at_schedule_day', 'day_code', ('employee_code', 'work_date')), ('at_time_record', 'day_item_code', 'at_schedule_day_item', 'day_item_code', ('employee_code', 'work_date')), ('at_work_readiness', 'day_item_code', 'at_schedule_day_item', 'day_item_code', ('employee_code', 'work_date')), ('at_time_checkout', 'time_record_code', 'at_time_record', 'time_record_code', ('employee_code', 'work_date')), ('at_schedule_day_item', 'schedule_member_code', 'at_schedule_member', 'schedule_member_code', ('employee_code', 'schedule_code')), ('at_schedule_day_item', 'schedule_item_code', 'at_schedule_item', 'schedule_item_code', ('schedule_code',)))

def validate_references(session):
    for child, column, parent, key in REFERENCES:
        bad = session.execute(text(
            f'SELECT 1 FROM "{child}" c WHERE c."{column}" IS NOT NULL '
            f'AND NOT EXISTS (SELECT 1 FROM "{parent}" p WHERE p."{key}"=c."{column}") LIMIT 1'
        )).first()
        if bad:
            raise HTTPException(409, f"Invalid reference: {child}.{column} -> {parent}.{key}")

    for table in ("at_time_record", "at_work_readiness"):
        bad = session.execute(text(f"SELECT 1 FROM {table} r JOIN at_schedule_day_item i ON i.day_item_code=r.day_item_code WHERE r.day_item_version IS NOT i.version LIMIT 1")).first()
        if bad:
            raise HTTPException(409, f"Schedule item version mismatch: {table}")

    for child, column, parent, key, fields in MATCHES:
        mismatch = ' OR '.join(f'c."{f}" IS NOT p."{f}"' for f in fields)
        bad = session.execute(text(
            f'SELECT 1 FROM "{child}" c JOIN "{parent}" p ON c."{column}"=p."{key}" '
            f'WHERE {mismatch} LIMIT 1'
        )).first()
        if bad:
            raise HTTPException(409, f"Parent-child identity mismatch: {child}.{column}")


def install_reference_validation(session_factory):
    @event.listens_for(session_factory, "before_commit")
    def check_before_commit(session):
        if session.get_bind().dialect.name != "sqlite":
            return
        # Flush ORM changes first; raw SQL writes are already in this transaction.
        session.flush()
        validate_references(session)
