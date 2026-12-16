"""Check the initialization allowlist without connecting to a company database."""
import unittest
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable, CreateIndex
from app.core.schema_init import ATTENDANCE_TABLES, attendance_metadata, initialize_attendance_tables

class AttendanceSchemaTests(unittest.TestCase):
    def test_sqlite_create_and_repeat(self):
        engine = create_engine("sqlite://")
        try:
            self.assertEqual(set(initialize_attendance_tables(engine)), ATTENDANCE_TABLES)
            self.assertEqual(set(inspect(engine).get_table_names()), ATTENDANCE_TABLES)
            self.assertEqual(initialize_attendance_tables(engine), [])
        finally:
            engine.dispose()

    def test_mysql_timestamp_default_type(self):
        from sqlalchemy import DateTime
        metadata = attendance_metadata("mysql")
        column = metadata.tables["at_action_logs"].c.occurred_at
        self.assertIsInstance(column.type, DateTime)
        self.assertIn("occurred_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP", str(CreateTable(column.table).compile(dialect=mysql.dialect())))

    def test_report_constraint_names_are_namespaced(self):
        from sqlalchemy import CheckConstraint
        table = attendance_metadata("mysql").tables["at_report_export_job"]
        checks = [c for c in table.constraints if isinstance(c, CheckConstraint)]
        self.assertEqual(len(checks), 5)
        self.assertTrue(all(c.name.startswith("ck_at_report_export_job_") for c in checks))

    def test_log_tables_have_no_foreign_keys(self):
        from app.core.schema_init import LOG_TABLES
        self.assertEqual(len(LOG_TABLES), 5)
        for dialect in ('sqlite', 'mysql'):
            metadata = attendance_metadata(dialect)
            for table in metadata.tables.values():
                for fk in table.foreign_keys:
                    self.assertNotIn(table.name, LOG_TABLES)
                    self.assertNotIn(fk.target_fullname.rsplit('.', 1)[0], LOG_TABLES)
            assignment = metadata.tables['at_location_assignment']
            # Direct authorization uses employee/location codes, not a legacy group FK.
            self.assertEqual(len(assignment.foreign_keys), 0)
            self.assertTrue({'assignment_code', 'employee_code', 'location_code', 'is_active'} <= set(assignment.c.keys()))
            self.assertNotIn('group_code', assignment.c)
            self.assertNotIn('at_emp_shift', metadata.tables)
            self.assertIn('at_unassigned_location', metadata.tables)

    def test_readiness_has_no_history_reference(self):
        for dialect in ('sqlite', 'mysql'):
            self.assertNotIn('emp_shift_log_code', attendance_metadata(dialect).tables['at_work_readiness'].c)

    def test_redundant_identifiers_removed(self):
        for dialect in ('sqlite', 'mysql'):
            md = attendance_metadata(dialect)
            self.assertNotIn('request_id', md.tables['at_time_checkout'].c)
            self.assertNotIn('idempotency_key', md.tables['at_action_logs'].c)
            self.assertIn('action_instance_id', md.tables['at_action_logs'].c)

    def test_mysql_ddl_compiles(self):
        metadata = attendance_metadata("mysql")
        self.assertEqual(set(metadata.tables), ATTENDANCE_TABLES)
        for table in metadata.sorted_tables:
            CreateTable(table).compile(dialect=mysql.dialect())
            for index in table.indexes:
                CreateIndex(index).compile(dialect=mysql.dialect())

if __name__ == "__main__":
    unittest.main()
