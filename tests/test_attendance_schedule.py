import sqlite3
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.attendance_schedule import AttendanceScheduleItem
from app.services.attendance_schedule import resolve_attendance_plan


class TestAttendanceSchedule(TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        database_path = Path(self.temporary_directory.name) / "attendance_schedule.db"
        source_path = Path(__file__).resolve().parents[2] / "database" / "guts_ess_dev.db"
        with sqlite3.connect(source_path) as source, sqlite3.connect(database_path) as target:
            source.backup(target)
        self.engine = create_engine(f"sqlite:///{database_path}")

    def tearDown(self):
        self.engine.dispose()
        self.temporary_directory.cleanup()

    def test_group_templates_and_individual_patterns(self):
        with Session(self.engine) as database:
            self.assertEqual(resolve_attendance_plan(database, "DHR001", date(2026, 10, 26)).shift_id, 101)
            self.assertEqual(resolve_attendance_plan(database, "DHR001", date(2026, 10, 31)).shift_id, 103)
            self.assertEqual(resolve_attendance_plan(database, "DUS001", date(2026, 11, 7)).shift_id, 103)
            self.assertEqual(resolve_attendance_plan(database, "DUS001", date(2026, 11, 7)).reason, "Half-day Saturday")
            self.assertEqual(resolve_attendance_plan(database, "DMG001", date(2026, 10, 31)).shift_id, 101)
            self.assertEqual(resolve_attendance_plan(database, "DNT001", date(2026, 10, 26)).shift_id, 102)

    def test_group_holiday_and_personal_wfh_override(self):
        with Session(self.engine) as database:
            holiday = resolve_attendance_plan(database, "DUS001", date(2026, 10, 29))
            self.assertEqual((holiday.day_type, holiday.shift_id), ("HOLIDAY", None))
            self.assertEqual((holiday.schedule_assign_id, holiday.schedule_id), (6, 6))
            weekly_off = resolve_attendance_plan(database, "DHR001", date(2026, 11, 1))
            self.assertEqual((weekly_off.day_type, weekly_off.shift_id), ("OFF", None))
            wfh = resolve_attendance_plan(database, "DWF001", date(2026, 10, 28))
            self.assertEqual((wfh.day_type, wfh.work_mode), ("WORK", "WFH"))
            self.assertEqual((wfh.checkin_location_type, wfh.checkout_location_type), ("UNREGISTERED", "UNREGISTERED"))
            self.assertEqual((wfh.checkin_location_id, wfh.checkout_location_id), (None, None))
            regular = resolve_attendance_plan(database, "DUS001", date(2026, 10, 28))
            self.assertEqual((regular.checkin_location_id, regular.checkout_location_id), (901, 902))
            mixed = resolve_attendance_plan(database, "DUS001", date(2026, 11, 3))
            self.assertEqual((mixed.checkin_location_type, mixed.checkout_location_type), ("REGISTERED", "UNREGISTERED"))
            self.assertEqual((mixed.checkin_location_id, mixed.checkout_location_id), (901, None))
            self.assertIsNone(resolve_attendance_plan(database, "NOTREAL", date(2026, 10, 28)))

    def test_weekday_name_and_reason_are_readable(self):
        with Session(self.engine) as database:
            half_day = database.get(AttendanceScheduleItem, 20)
            self.assertEqual((half_day.day_name, half_day.reason), ("Saturday", "Half-day Saturday"))
            weekly_off = database.get(AttendanceScheduleItem, 7)
            self.assertEqual((weekly_off.day_name, weekly_off.reason), ("Sunday", "Regular weekly day off"))

    def test_assignments_reference_schedules_and_shifts_live_on_days(self):
        with sqlite3.connect(self.engine.url.database) as database:
            assignment_columns = {row[1] for row in database.execute("PRAGMA table_info(at_schedule_assignment)")}
            schedule_columns = {row[1] for row in database.execute("PRAGMA table_info(at_attendance_schedule_item)")}
            employee_columns = {row[1] for row in database.execute("PRAGMA table_info(employees)")}
            missing = database.execute("SELECT COUNT(*) FROM at_schedule_assignment WHERE schedule_id IS NULL").fetchone()[0]
        self.assertNotIn("weekday", assignment_columns)
        self.assertNotIn("shift_id", assignment_columns)
        self.assertNotIn("assignment_kind", assignment_columns)
        self.assertIn("shift_id", schedule_columns)
        self.assertNotIn("shift_id", employee_columns)
        self.assertEqual(missing, 0)

    def test_punch_columns_follow_each_punch(self):
        with sqlite3.connect(self.engine.url.database) as database:
            columns = [row[1] for row in database.execute("PRAGMA table_info(at_time_record)")]
        checkin = columns.index("checkin")
        checkout = columns.index("checkout")
        self.assertEqual(columns[checkin:checkin + 5], [
            "checkin", "checkin_location_type", "checkin_location_id", "checkin_lat", "checkin_lng",
        ])
        self.assertEqual(columns[checkout:checkout + 5], [
            "checkout", "checkout_location_type", "checkout_location_id", "checkout_lat", "checkout_lng",
        ])

    def test_hr_can_assign_a_different_template_each_week(self):
        weeks = (
            ("2027-03-01", "2027-03-07", 2),
            ("2027-03-08", "2027-03-14", 1),
            ("2027-03-15", "2027-03-21", 2),
            ("2027-03-22", "2027-03-28", 1),
            ("2027-03-29", "2027-04-04", 3),
        )
        with sqlite3.connect(self.engine.url.database) as database:
            database.executemany(
                """INSERT INTO at_schedule_assignment (
                    target_scope, target_id, schedule_id,
                    effective_from, effective_to, checkin_location_type,
                    checkout_location_type, created_by
                ) VALUES ('EMPLOYEE', 'DUS001', ?, ?, ?, 'REGISTERED', 'REGISTERED', 'DHR001')""",
                ((schedule_id, start, end) for start, end, schedule_id in weeks),
            )
        with Session(self.engine) as database:
            self.assertEqual(resolve_attendance_plan(database, "DUS001", date(2027, 3, 6)).day_type, "WORK")
            self.assertEqual(resolve_attendance_plan(database, "DUS001", date(2027, 3, 13)).day_type, "OFF")
            self.assertEqual(resolve_attendance_plan(database, "DUS001", date(2027, 3, 20)).day_type, "WORK")
            self.assertEqual(resolve_attendance_plan(database, "DUS001", date(2027, 3, 27)).day_type, "OFF")
            self.assertEqual(resolve_attendance_plan(database, "DUS001", date(2027, 4, 3)).shift_id, 103)

    def test_hr_monthly_65655_half_restarts_each_month(self):
        with Session(self.engine) as database:
            for day in (date(2026, 11, 14), date(2026, 11, 28), date(2026, 12, 12), date(2027, 1, 9)):
                plan = resolve_attendance_plan(database, "380105", day)
                self.assertEqual((plan.day_type, plan.shift_id), ("OFF", None), day)
            for day in (date(2026, 11, 7), date(2026, 11, 21), date(2026, 12, 5), date(2027, 1, 16)):
                plan = resolve_attendance_plan(database, "380105", day)
                self.assertEqual((plan.day_type, plan.shift_id), ("WORK", 101), day)
            fifth_saturday = resolve_attendance_plan(database, "380105", date(2027, 1, 30))
            self.assertEqual((fifth_saturday.day_type, fifth_saturday.shift_id), ("WORK", 103))
            self.assertEqual(resolve_attendance_plan(database, "380105", date(2027, 2, 6)).shift_id, 101)
