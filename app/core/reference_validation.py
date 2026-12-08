"""Application-enforced integrity for the removed SQLite foreign keys.

Checks run in the same write transaction, including raw SQL writes made by
scheduling services. No automatic cascade/delete. External database writers
must perform the same validation. Canonical code relationships are checked before commit.
"""
from fastapi import HTTPException
from app.core.table_registry import get_table
from sqlalchemy import event, select, literal, or_, inspect
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.dml import Insert, Update, Delete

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

_WRITES = "ess_reference_write_tables"
_UNKNOWN = "ess_reference_unknown_write"
_PARENT_CHANGES = "ess_reference_parent_changes"

def record_parent_change(session, name, fields=None):
    changes = session.info.setdefault(_PARENT_CHANGES, {})
    if name in changes and changes[name] is None:
        return
    if fields is None:
        changes[name] = None
    else:
        changes.setdefault(name, set()).update(fields)

def install_reference_validation(session_factory):
    @event.listens_for(session_factory, "do_orm_execute")
    def track_statement(state):
        statement = state.statement
        if isinstance(statement, (Insert, Update, Delete)):
            name = getattr(statement.table, "name", None)
            if name:
                state.session.info.setdefault(_WRITES, set()).add(name)
                # Core UPDATE/DELETE can change parent keys; conservatively
                # check their live dependents. INSERT cannot invalidate them.
                if isinstance(statement, (Update, Delete)):
                    record_parent_change(state.session, name)
            else:
                state.session.info[_UNKNOWN] = True
        elif isinstance(statement, TextClause):
            # Textual SQL cannot reliably expose affected tables. Fail closed
            # for unclassified writes rather than silently skipping integrity.
            if statement.text.lstrip().upper().split(None, 1)[0:1] not in (["SELECT"], ["SHOW"], ["EXPLAIN"]):
                state.session.info[_UNKNOWN] = True

    @event.listens_for(session_factory, "before_flush")
    def track_orm(session, context, instances):
        for obj in set(session.new).union(session.dirty, session.deleted):
            state = inspect(obj)
            mapper = state.mapper
            if obj in session.dirty and obj not in session.new and obj not in session.deleted:
                # Password/profile/status edits do not invalidate employee-code
                # references unless the referenced columns themselves changed.
                changed = {}
                for prop in mapper.column_attrs:
                    if state.attrs[prop.key].history.has_changes():
                        for column in prop.columns:
                            changed.setdefault(column.table.name, set()).add(column.name)
                for name, fields in changed.items():
                    session.info.setdefault(_WRITES, set()).add(name)
                    record_parent_change(session, name, fields)
            else:
                for table in mapper.tables:
                    session.info.setdefault(_WRITES, set()).add(table.name)
                    if obj in session.deleted:
                        record_parent_change(session, table.name)

    @event.listens_for(session_factory, "after_transaction_end")
    def clear_tracking(session, transaction):
        if transaction.parent is None:
            session.info.pop(_WRITES, None)
            session.info.pop(_UNKNOWN, None)
            session.info.pop(_PARENT_CHANGES, None)

    @event.listens_for(session_factory, "before_commit")
    def check_before_commit(session):
        if session.get_bind().dialect.name not in {"sqlite", "mysql"}:
            return
        session.flush()
        if session.info.get(_UNKNOWN):
            validate_references(session, include_history=False)
            return
        tables = set(session.info.get(_WRITES, ()))
        tables.update(session.info.get(_SCOPE_KEY, ()))
        if tables:
            validate_references(session, tables, include_history=False,
                                parent_changes=session.info.get(_PARENT_CHANGES, {}))
