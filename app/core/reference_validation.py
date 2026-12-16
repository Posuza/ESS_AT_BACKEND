"""Explicit reference checks for maintenance and owning services.

Never installed on the application SessionLocal. Historical checks are
diagnostics only; routine writes use local business rules.
"""
from fastapi import HTTPException
from app.core.table_registry import get_table
from sqlalchemy import select, literal, or_

REFERENCES = (
    ('at_calendar_item','employee_group_code','at_employee_group','employee_group_code'),
    ('at_calendar_item','group_shift_code','at_group_shift','group_shift_code'),
    ('at_employee_group_assignment','employee_group_code','at_employee_group','employee_group_code'),
    ('at_emp_shift_adjustment','assignment_code','at_employee_group_assignment','assignment_code'),
    ('at_emp_shift_adjustment','from_calendar_item_code','at_calendar_item','calendar_item_code'),
    ('at_emp_shift_adjustment','to_calendar_item_code','at_calendar_item','calendar_item_code'),
    ('at_location_assignment','location_code','at_site_location','location_code'),
    ('at_time_record_log','time_record_code','at_time_record','time_record_code'),
    ('at_time_checkout','time_record_code','at_time_record','time_record_code'),
)
MATCHES = (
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
    for child,column,parent,key,fields in MATCHES:
        if not include_history and (child.endswith('_log') or parent.endswith('_log')):
            continue
        if not relevant(child, parent, (key, *fields)):
            continue
        c,p=table(child).alias('c'),table(parent).alias('p')
        mismatch=or_(*(c.c[f].is_distinct_from(p.c[f]) for f in fields))
        if session.execute(select(literal(1)).select_from(c.join(p,c.c[column]==p.c[key])).where(mismatch).limit(1)).first():
            raise HTTPException(409,f"Parent-child identity mismatch: {child}.{column}")

