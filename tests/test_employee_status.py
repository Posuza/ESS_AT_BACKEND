from unittest import TestCase

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.security.employee_status import is_employee_active


class TestEmployeeStatus(TestCase):
    def test_only_database_boolean_one_is_active(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "CREATE TABLE employees (employee_code TEXT PRIMARY KEY, is_active BOOLEAN NOT NULL)"
                )
                connection.exec_driver_sql(
                    "INSERT INTO employees VALUES ('ACTIVE', 1), ('INACTV', 0), ('BADVAL', 'z')"
                )

            with Session(engine) as session:
                self.assertTrue(is_employee_active(session, "ACTIVE"))
                self.assertFalse(is_employee_active(session, "INACTV"))
                self.assertFalse(is_employee_active(session, "BADVAL"))
                self.assertFalse(is_employee_active(session, "ABSENT"))
        finally:
            engine.dispose()
