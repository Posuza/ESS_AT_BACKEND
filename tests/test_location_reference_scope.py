"""Regression tests for independent transactions, history and live edit versions."""
import unittest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, insert, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import NoSuchTableError
from fastapi import HTTPException

from app.core.reference_validation import validate_references
from app.core.at_auditlog import dedicated_history, should_emit_request_audit
from app.core.code_sequences import writer_lock
from app.core.database import SessionLocal
from app.api.endpoints.scheduling.emp_shifts import shift_edit_version


class TestIndependentOperations(unittest.TestCase):
    def test_actual_application_session_factory_does_not_need_attendance_tables(self):
        engine = create_engine("sqlite://")
        try:
            metadata = MetaData()
            group = Table("at_user_group", metadata, Column("id", Integer, primary_key=True))
            metadata.create_all(engine)
            with SessionLocal(bind=engine) as session:
                writer_lock(session)
                session.execute(insert(group).values(id=1))
                session.commit()
                self.assertEqual(session.execute(select(group.c.id)).scalar_one(), 1)
        finally:
            engine.dispose()

    def test_explicit_diagnostics_still_available(self):
        engine = create_engine("sqlite://")
        try:
            metadata = MetaData()
            Table("at_site_location", metadata, Column("location_code", String, primary_key=True))
            assignment = Table("at_location_assignment", metadata, Column("id", Integer, primary_key=True),
                               Column("location_code", String))
            metadata.create_all(engine)
            with sessionmaker(bind=engine)() as session:
                session.execute(insert(assignment).values(id=1, location_code="MISSING"))
                with self.assertRaises(HTTPException) as exc:
                    validate_references(session, {"at_location_assignment"}, include_history=False)
                self.assertEqual(exc.exception.status_code, 409)
                session.rollback()
                with self.assertRaises(NoSuchTableError):
                    validate_references(session)
        finally:
            engine.dispose()

    def test_dedicated_history_skips_only_successful_request_duplicate(self):
        @dedicated_history
        def endpoint():
            pass

        self.assertFalse(should_emit_request_audit(endpoint, 200))
        self.assertFalse(should_emit_request_audit(endpoint, 201))
        self.assertTrue(should_emit_request_audit(endpoint, 403))
        self.assertTrue(should_emit_request_audit(endpoint, 500))
        self.assertTrue(should_emit_request_audit(lambda: None, 200))
        self.assertTrue(should_emit_request_audit(None, 200))

    def test_shift_edit_version_uses_live_values_only(self):
        row = {"emp_shift_code": "D123-1", "shift_name": "Morning", "locked": False}
        token = shift_edit_version(row)
        self.assertEqual(token, shift_edit_version(dict(reversed(list(row.items())))))
        self.assertEqual(token, shift_edit_version(dict(row, locked=True)))
        self.assertNotEqual(token, shift_edit_version(dict(row, shift_name="Night")))


if __name__ == "__main__":
    unittest.main()
