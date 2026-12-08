"""Regression tests: the employee-shift audit table is not a live dependency."""
from datetime import date, datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sqlalchemy import Column, Date, MetaData, String, Table
from app.services.scheduling import attendance_schedule as schedule
from app.services.scheduling import session_attendance
from app.services import work_readiness


class LiveShiftWithoutHistoryTests(TestCase):
    def setUp(self):
        self.day = date(2026, 12, 9)
        self.code = "DTEST09122026-1"
        self.shift = Table(
            "at_emp_shift", MetaData(),
            Column("emp_shift_code", String),
            Column("employee_code", String),
            Column("work_date", Date),
            Column("status", String),
            Column("planned_start_at", String),
        )
        self.db = Mock()

    def current_table(self, db, name):
        self.assertEqual(name, "at_emp_shift")
        return self.shift

    def test_no_shift_returns_empty_without_history_query(self):
        self.db.execute.return_value.mappings.return_value.all.return_value = []
        with patch.object(schedule, "get_table", side_effect=self.current_table) as get_table:
            self.assertEqual(schedule.published_plans(self.db, "TEST", self.day), [])
        get_table.assert_called_once_with(self.db, "at_emp_shift")

    def test_active_shift_resolves_without_any_audit_row(self):
        row = dict(
            emp_shift_code=self.code, employee_code="TEST", work_date=self.day,
            status="ACTIVE", shift_name="Day", shift_type="WORK",
            planned_start_at="2026-12-09 08:00:00",
            planned_end_at="2026-12-09 17:00:00",
            checkin_open_at="2026-12-09 07:00:00",
            checkin_close_at="2026-12-09 09:00:00",
            checkout_open_at="2026-12-09 16:00:00",
            checkout_close_at="2026-12-09 18:00:00",
            checkin_location_type="UNSPECIFIED", checkout_location_type="GROUP_ASSIGNMENT",
            grace_in_minutes=10, grace_out_minutes=5,
        )
        self.db.execute.return_value.mappings.return_value.all.return_value = [row]
        with patch.object(schedule, "get_table", side_effect=self.current_table) as get_table:
            plan = schedule.published_plans(self.db, "TEST", self.day)[0]
        get_table.assert_called_once_with(self.db, "at_emp_shift")
        self.assertEqual(plan.day_type, "WORK")
        self.assertEqual(plan.schedule_session_id, self.code)
        self.assertIsNone(plan.snapshot["emp_shift_log_code"])
        self.assertEqual(plan.snapshot["shift_rules_snapshot"]["grace_in_minutes"], 10)
        from app.services.attendance_window import build_plan_window
        self.assertEqual(build_plan_window(self.db, plan).end, datetime(2026, 12, 9, 17))

    def test_checkout_uses_active_shift_not_archived_revision(self):
        record = SimpleNamespace(
            schedule_session_id=self.code, emp_shift_code=self.code,
            employee_code="TEST", work_date=self.day,
        )
        plan = SimpleNamespace(day_type="WORK")
        with patch.object(session_attendance, "resolve_attendance_plan", return_value=plan) as resolve:
            self.assertIs(session_attendance.record_plan(self.db, record), plan)
        resolve.assert_called_once_with(self.db, "TEST", self.day, session_id=self.code)

    def test_no_shift_does_not_query_readiness_history(self):
        with patch.object(work_readiness, "selected_plan", return_value=None), \
             patch.object(work_readiness, "_work_date", return_value=self.day), \
             patch.object(work_readiness, "_find") as find:
            result = work_readiness.readiness_status(
                self.db, "TEST", now=datetime(2026, 12, 9, 12)
            )
        find.assert_not_called()
        self.assertFalse(result["ready"])
        self.assertFalse(result["readiness_window_open"])
        self.assertEqual(result["status"], "NONE")
