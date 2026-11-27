from datetime import date, datetime, time
from types import SimpleNamespace
from unittest import TestCase

from app.services.attendance_report_status import attendance_flags


class TestAttendanceReportStatus(TestCase):
    def test_allowed_punches_can_still_be_late_and_early(self):
        shift = SimpleNamespace(
            start_time=time(8), end_time=time(17), crosses_midnight=False,
            grace_in_minutes=0, grace_out_minutes=0,
        )
        flags, late, early = attendance_flags(
            work_date=date(2026, 10, 29), shift=shift,
            checkin="2026-10-29 11:00:00", checkout="2026-10-29 14:29:49",
            now=datetime(2026, 10, 30),
        )
        self.assertEqual(flags, ["LATE", "EARLY"])
        self.assertEqual((late, early), (180, 151))

    def test_overnight_shift_uses_next_day_checkout_and_grace(self):
        shift = SimpleNamespace(
            start_time=time(20), end_time=time(5), crosses_midnight=True,
            grace_in_minutes=5, grace_out_minutes=10,
        )
        flags, late, early = attendance_flags(
            work_date=date(2026, 11, 5), shift=shift,
            checkin="2026-11-05 20:04:00", checkout="2026-11-06 04:55:00",
            now=datetime(2026, 11, 6, 6),
        )
        self.assertEqual(flags, ["ON_TIME"])
        self.assertEqual((late, early), (0, 0))

    def test_missing_punch_is_not_reported_before_shift_ends(self):
        shift = SimpleNamespace(
            start_time=time(8), end_time=time(17), crosses_midnight=False,
            grace_in_minutes=0, grace_out_minutes=0,
        )
        before, _, _ = attendance_flags(
            work_date=date(2026, 10, 30), shift=shift,
            checkin=None, checkout=None, now=datetime(2026, 10, 30, 9),
        )
        after, _, _ = attendance_flags(
            work_date=date(2026, 10, 30), shift=shift,
            checkin=None, checkout=None, now=datetime(2026, 10, 30, 18),
        )
        self.assertEqual(before, ["UPCOMING"])
        self.assertEqual(after, ["MISSING_PUNCH"])
