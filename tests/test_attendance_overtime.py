from datetime import date, time
from unittest import TestCase

from pydantic import ValidationError

from app.schemas.shift import ShiftBase
from app.services.attendance_overtime import calculate_overtime_minutes


class TestAttendanceOvertime(TestCase):
    def test_fixed_day_and_night_periods(self):
        cases = (
            ("08:00", "19:00", time(8), time(17), time(17), time(20), 120),
            ("20:00", "2026-10-28 06:30", time(20), time(5), time(5), time(8), 90),
            ("08:00", "21:00", time(8), time(17), time(17), time(20), 180),
        )
        for checkin, checkout, shift_start, shift_end, overtime_start, overtime_end, expected in cases:
            with self.subTest(checkout=checkout):
                self.assertEqual(calculate_overtime_minutes(
                    work_date=date(2026, 10, 27), checkin=checkin, checkout=checkout,
                    shift_start=shift_start, shift_end=shift_end,
                    overtime_mode="FIXED", overtime_start=overtime_start,
                    overtime_end=overtime_end,
                ), expected)

    def test_additional_and_no_overtime(self):
        details = dict(
            work_date=date(2026, 10, 27), checkin="20:00", checkout="06:00",
            shift_start=time(20), shift_end=time(5),
            overtime_start=None, overtime_end=None,
        )
        self.assertEqual(calculate_overtime_minutes(**details, overtime_mode="ADDITIONAL"), 60)
        self.assertEqual(calculate_overtime_minutes(**details, overtime_mode="NONE"), 0)
        self.assertEqual(calculate_overtime_minutes(**{**details, "checkout": None}, overtime_mode="ADDITIONAL"), 0)

        day_details = {**details, "checkin": "08:00", "checkout": "19:30",
                       "shift_start": time(8), "shift_end": time(17)}
        self.assertEqual(calculate_overtime_minutes(**day_details, overtime_mode="ADDITIONAL"), 150)
        self.assertEqual(calculate_overtime_minutes(**day_details, overtime_mode="NONE"), 0)

    def test_fixed_mode_requires_times(self):
        details = dict(
            shift_name_en="Test", shift_name_th="Test", start_time="08:00",
            end_time="17:00", work_minutes=480, effective_from="2026-10-27",
        )
        with self.assertRaises(ValidationError):
            ShiftBase.model_validate({**details, "overtime_mode": "FIXED"})
        with self.assertRaises(ValidationError):
            ShiftBase.model_validate({**details, "overtime_mode": "NONE", "overtime_start_time": "17:00"})
        self.assertEqual(ShiftBase.model_validate({
            **details, "overtime_mode": "FIXED",
            "overtime_start_time": "17:00", "overtime_end_time": "20:00",
        }).overtime_mode, "FIXED")
