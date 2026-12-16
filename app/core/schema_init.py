"""Explicit allowlist for first-time attendance table initialization.

No ALTER, DROP, seed, or unrelated company table creation.
"""
import logging

from sqlalchemy import MetaData, String, Text, inspect, text
from sqlalchemy.schema import CreateTable, CreateIndex

from app.core.orm import Base
import app.models  # register mappings and Core tables
import app.models.work_readiness  # register readiness

log = logging.getLogger(__name__)

ATTENDANCE_TABLES = frozenset("""
at_action_logs at_action_registry at_auditlog at_authority
at_emp_shift_log at_location_assignment at_unassigned_location at_location_assignment_log
at_policies at_policy_assignments at_report_export_job
at_employee_group at_group_shift at_calendar_item
at_employee_group_assignment at_emp_shift_adjustment
at_site_location at_time_checkout at_time_record at_time_record_log
at_work_readiness
""".split())

APPEND_ONLY = {
    "at_location_assignment_log": "direct_location_log",
    "at_emp_shift_log": "emp_shift_log",
    "at_time_record_log": "time_record_log",
}

LOG_TABLES = frozenset(name for name in ATTENDANCE_TABLES if 'log' in name)

def attendance_metadata(dialect_name):
    missing = ATTENDANCE_TABLES - set(Base.metadata.tables)
    if missing:
        raise RuntimeError("Unregistered attendance tables: " + ", ".join(sorted(missing)))
    metadata = MetaData()
    for name in sorted(ATTENDANCE_TABLES):
        Base.metadata.tables[name].to_metadata(metadata)
    # History references are plain codes; reject accidental log FK dependencies.
    for table in metadata.tables.values():
        for fk in table.foreign_keys:
            if table.name in LOG_TABLES or fk.target_fullname.rsplit('.', 1)[0] in LOG_TABLES:
                raise RuntimeError(f'Unexpected log foreign key: {table.name}: {fk.target_fullname}')
    # SQLite does not support MySQL's inline ON UPDATE clause.
    for table in metadata.tables.values():
        for column in table.columns:
            default = column.server_default
            if default is not None and hasattr(default, "arg"):
                value = str(default.arg)
                if dialect_name == "sqlite" and value == "CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP":
                    from sqlalchemy import DefaultClause
                    column.server_default = DefaultClause(text("CURRENT_TIMESTAMP"))
                if dialect_name == "mysql" and isinstance(column.type, Text) and value == "'UNKNOWN'":
                    column.type = String(64)
        if dialect_name == "mysql":
            table.dialect_options["mysql"]["engine"] = "InnoDB"
            table.dialect_options["mysql"]["charset"] = "utf8mb4"
    return metadata

def initialize_attendance_tables(engine):
    metadata = attendance_metadata(engine.dialect.name)
    if engine.dialect.name not in {"sqlite", "mysql"}:
        raise RuntimeError("Unsupported attendance database")
    with engine.begin() as connection:
        before = set(inspect(connection).get_table_names())
        missing = ATTENDANCE_TABLES - before
        # Compile all missing DDL before issuing any CREATE statements.
        for table in metadata.sorted_tables:
            if table.name in missing:
                CreateTable(table).compile(dialect=engine.dialect)
                for index in table.indexes:
                    CreateIndex(index).compile(dialect=engine.dialect)
        metadata.create_all(connection, checkfirst=True)
        # Install append-only guards on newly created log tables only.
        for table, prefix in APPEND_ONLY.items():
            if table not in missing:
                continue
            for action in ("UPDATE", "DELETE"):
                name = prefix + "_no_" + action.lower()
                if engine.dialect.name == "sqlite":
                    sql = f"CREATE TRIGGER {name} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Append-only audit log'); END"
                else:
                    sql = f"CREATE TRIGGER {name} BEFORE {action} ON {table} FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Append-only audit log'"
                connection.exec_driver_sql(sql)
        after = set(inspect(connection).get_table_names())
        if ATTENDANCE_TABLES - after:
            raise RuntimeError("Attendance schema initialization incomplete")
    created = sorted(after - before)
    log.info("Attendance schema: %d created, %d existing; created=%s",
             len(created), len(ATTENDANCE_TABLES & before), created)
    return created
