"""Application-enforced integrity for the removed SQLite foreign keys.

Checks run in the same write transaction, including raw SQL writes made by
scheduling services. No automatic cascade/delete. External database writers
must perform the same validation. Canonical code relationships are checked before commit.
"""
from fastapi import HTTPException
from app.core.table_registry import get_table
from sqlalchemy import event, select, Table, MetaData, literal, or_

REFERENCES = (
    ('at_location_assignment','location_code','at_site_location','location_code'),
    ('at_time_record_log','time_record_code','at_time_record','time_record_code'),
    ('at_schedule_template_item','schedule_template_code','at_schedule_template','schedule_template_code'),
    ('at_emp_shift','employee_code','employees','employee_code'),
    ('at_time_record','emp_shift_code','at_emp_shift','emp_shift_code'),
    ('at_work_readiness','emp_shift_code','at_emp_shift','emp_shift_code'),
    ('at_work_readiness','emp_shift_log_code','at_emp_shift_log','emp_shift_log_code'),
    ('at_time_checkout','time_record_code','at_time_record','time_record_code'),
)
MATCHES = (
    ('at_time_record','emp_shift_code','at_emp_shift','emp_shift_code',('employee_code','work_date')),
    ('at_work_readiness','emp_shift_code','at_emp_shift','emp_shift_code',('employee_code','work_date')),
    ('at_work_readiness','emp_shift_log_code','at_emp_shift_log','emp_shift_log_code',('emp_shift_code',)),
    ('at_time_checkout','time_record_code','at_time_record','time_record_code',('employee_code','work_date')),
)

_SCOPE_KEY = "ess_reference_validation_scope"

def commit_with_reference_scope(session, *tables):
    """Commit a transaction whose write tables are known by its owning service.

    Unscoped callers retain full validation. The scope is temporary, including
    when commit raises; callers must roll back failed transactions as usual.
    """
    if _SCOPE_KEY in session.info:
        raise RuntimeError("Nested reference validation scope")
    session.info[_SCOPE_KEY] = frozenset(tables)
    try:
        session.commit()
    finally:
        session.info.pop(_SCOPE_KEY, None)

def validate_references(session, tables=None):
    def relevant(*names):
        return tables is None or any(name in tables for name in names)
    def table(name):
        return get_table(session,name)
    for child,column,parent,key in REFERENCES:
        if not relevant(child, parent):
            continue
        c,p=table(child).alias('c'),table(parent).alias('p')
        exists=select(literal(1)).where(p.c[key]==c.c[column]).exists()
        if session.execute(select(literal(1)).select_from(c).where(c.c[column].is_not(None),~exists).limit(1)).first():
            raise HTTPException(409,f"Invalid reference: {child}.{column} -> {parent}.{key}")
    if relevant('at_emp_shift_log', 'at_emp_shift'):
        l=table('at_emp_shift_log').alias('l')
        d=table('at_emp_shift_log').alias('d')
        s=table('at_emp_shift').alias('s')
        live=select(literal(1)).where(s.c.emp_shift_code==l.c.emp_shift_code).exists()
        deleted=select(literal(1)).where(d.c.emp_shift_code==l.c.emp_shift_code,d.c.action=='DELETED',d.c.before_data.is_not(None)).exists()
        if session.execute(select(literal(1)).select_from(l).where(~live,~deleted).limit(1)).first():
            raise HTTPException(409,"Missing shift deletion history")
    for child,column,parent,key,fields in MATCHES:
        if not relevant(child, parent):
            continue
        c,p=table(child).alias('c'),table(parent).alias('p')
        mismatch=or_(*(c.c[f].is_distinct_from(p.c[f]) for f in fields))
        if session.execute(select(literal(1)).select_from(c.join(p,c.c[column]==p.c[key])).where(mismatch).limit(1)).first():
            raise HTTPException(409,f"Parent-child identity mismatch: {child}.{column}")

def install_reference_validation(session_factory):
    @event.listens_for(session_factory, "before_commit")
    def check_before_commit(session):
        if session.get_bind().dialect.name not in {"sqlite", "mysql"}:
            return
        # The migration smoke test uses an empty schema; actual writes require the full schema.
        # Flush ORM changes first; raw SQL writes are already in this transaction.
        session.flush()
        validate_references(session, session.info.get(_SCOPE_KEY))
