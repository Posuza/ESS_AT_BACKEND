"""Explicit reference checks for maintenance and owning services.

Never installed on the application SessionLocal. Historical checks are
diagnostics only; routine writes use local business rules.
"""
from fastapi import HTTPException
from app.core.table_registry import get_table
from sqlalchemy import select, literal, or_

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

def validate_references(session, tables=None, *, include_history=True, parent_changes=None):
    def relevant(child, parent, parent_fields=()):
        if tables is None or child in tables:
            return True
        if parent_changes is None:
            return parent in tables
        if parent not in parent_changes:
            return False
        changed = parent_changes[parent]
        return changed is None or bool(set(parent_fields) & changed)
    def table(name):
        return get_table(session,name)
    for child,column,parent,key in REFERENCES:
        if not include_history and (child.endswith('_log') or parent.endswith('_log')):
            continue
        if not relevant(child, parent, (key,)):
            continue
        c,p=table(child).alias('c'),table(parent).alias('p')
        exists=select(literal(1)).where(p.c[key]==c.c[column]).exists()
        if session.execute(select(literal(1)).select_from(c).where(c.c[column].is_not(None),~exists).limit(1)).first():
            raise HTTPException(409,f"Invalid reference: {child}.{column} -> {parent}.{key}")
    if include_history and relevant('at_emp_shift_log', 'at_emp_shift'):
        l=table('at_emp_shift_log').alias('l')
        d=table('at_emp_shift_log').alias('d')
        s=table('at_emp_shift').alias('s')
        live=select(literal(1)).where(s.c.emp_shift_code==l.c.emp_shift_code).exists()
        deleted=select(literal(1)).where(d.c.emp_shift_code==l.c.emp_shift_code,d.c.action=='DELETED',d.c.before_data.is_not(None)).exists()
        if session.execute(select(literal(1)).select_from(l).where(~live,~deleted).limit(1)).first():
            raise HTTPException(409,"Missing shift deletion history")
    for child,column,parent,key,fields in MATCHES:
        if not include_history and (child.endswith('_log') or parent.endswith('_log')):
            continue
        if not relevant(child, parent, (key, *fields)):
            continue
        c,p=table(child).alias('c'),table(parent).alias('p')
        mismatch=or_(*(c.c[f].is_distinct_from(p.c[f]) for f in fields))
        if session.execute(select(literal(1)).select_from(c.join(p,c.c[column]==p.c[key])).where(mismatch).limit(1)).first():
            raise HTTPException(409,f"Parent-child identity mismatch: {child}.{column}")

