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

    def test_mysql_ddl_compiles(self):
        metadata = attendance_metadata("mysql")
        self.assertEqual(set(metadata.tables), ATTENDANCE_TABLES)
        for table in metadata.sorted_tables:
            CreateTable(table).compile(dialect=mysql.dialect())
            for index in table.indexes:
                CreateIndex(index).compile(dialect=mysql.dialect())

if __name__ == "__main__":
    unittest.main()
