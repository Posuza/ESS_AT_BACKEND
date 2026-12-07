"""Application-enforced integrity for the removed SQLite foreign keys.

Checks run in the same write transaction, including raw SQL writes made by
scheduling services. No automatic cascade/delete. External database writers
must perform the same validation. Canonical code relationships are checked before commit.
"""
from fastapi import HTTPException
from sqlalchemy import event, text

REFERENCES = (
    ('at_schedule_template_item','schedule_template_code','at_schedule_template','schedule_template_code'),
    ('at_emp_shift','employee_code','employees','employee_code'),
    ('at_time_record','emp_shift_code','at_emp_shift','emp_shift_code'),
    ('at_work_readiness','emp_shift_code','at_emp_shift','emp_shift_code'),
    ('at_work_readiness','emp_shift_log_code','at_emp_shift_log','emp_shift_log_code'),
    ('at_time_checkout','time_record_code','at_time_record','time_record_code'),
    ('at_assignment','emp_shift_code','at_emp_shift','emp_shift_code'),
    ('at_assignment','time_record_code','at_time_record','time_record_code'),
    ('at_assignment','parent_assignment_code','at_assignment','assignment_code'),
    ('at_assignment_change_log','assignment_code','at_assignment','assignment_code'),
)
MATCHES = (
    ('at_time_record','emp_shift_code','at_emp_shift','emp_shift_code',('employee_code','work_date')),
    ('at_work_readiness','emp_shift_code','at_emp_shift','emp_shift_code',('employee_code','work_date')),
    ('at_work_readiness','emp_shift_log_code','at_emp_shift_log','emp_shift_log_code',('emp_shift_code',)),
    ('at_time_checkout','time_record_code','at_time_record','time_record_code',('employee_code','work_date')),
    ('at_assignment','emp_shift_code','at_emp_shift','emp_shift_code',('work_date',)),
)

def validate_references(session):
    for child, column, parent, key in REFERENCES:
        bad = session.execute(text(
            f'SELECT 1 FROM "{child}" c WHERE c."{column}" IS NOT NULL '
            f'AND NOT EXISTS (SELECT 1 FROM "{parent}" p WHERE p."{key}"=c."{column}") LIMIT 1'
        )).first()
        if bad:
            raise HTTPException(409, f"Invalid reference: {child}.{column} -> {parent}.{key}")

    bad=session.execute(text("""SELECT 1 FROM at_time_record r
        LEFT JOIN at_attendance_schema_migration_archive a ON a.source_table='at_time_record' AND a.record_code=r.time_record_code
        LEFT JOIN at_emp_shift_log l ON l.emp_shift_log_code=json_extract(a.original_data,'$.emp_shift_log_code') AND l.emp_shift_code=r.emp_shift_code
        WHERE r.emp_shift_code IS NOT NULL AND l.emp_shift_log_code IS NULL LIMIT 1""")).first()
    if bad: raise HTTPException(409,'Invalid archived attendance shift revision')

    # History may outlive a current shift only after a recorded deletion.
    bad = session.execute(text("""SELECT 1 FROM at_emp_shift_log l
        WHERE NOT EXISTS (SELECT 1 FROM at_emp_shift s WHERE s.emp_shift_code=l.emp_shift_code)
        AND NOT EXISTS (SELECT 1 FROM at_emp_shift_log d WHERE d.emp_shift_code=l.emp_shift_code
        AND d.action='DELETED' AND d.before_data IS NOT NULL) LIMIT 1""")).first()
    if bad:
        raise HTTPException(409, "Missing shift deletion history")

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
