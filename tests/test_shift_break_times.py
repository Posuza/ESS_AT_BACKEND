from datetime import date, time
from unittest import TestCase

from pydantic import ValidationError

from app.schemas.shift import ShiftBase


class TestShiftBreakTimes(TestCase):
    def shift(self, **overrides):
        values = {
            "shift_name_en": "Test shift",
            "shift_name_th": "กะทดสอบ",
            "start_time": time(8),
            "end_time": time(17),
            "break_minutes": 60,
            "work_minutes": 480,
            "effective_from": date(2026, 1, 1),
        }
        return ShiftBase(**(values | overrides))

    def test_saved_day_break(self):
        shift = self.shift(break_start_time=time(12), break_end_time=time(13))
        self.assertEqual(shift.break_minutes, 60)

    def test_saved_overnight_break(self):
        shift = self.shift(
            start_time=time(20), end_time=time(5), crosses_midnight=True,
            break_start_time=time(23, 30), break_end_time=time(0, 30),
        )
        self.assertEqual(shift.break_end_time, time(0, 30))

    def test_legacy_total_without_exact_times(self):
        self.assertIsNone(self.shift().break_start_time)

    def test_break_times_must_match_total(self):
        with self.assertRaises(ValidationError):
            self.shift(break_start_time=time(11, 30), break_end_time=time(13))

    def test_break_times_must_be_paired_and_inside_shift(self):
        with self.assertRaises(ValidationError):
            self.shift(break_start_time=time(12))
        with self.assertRaises(ValidationError):
            self.shift(break_start_time=time(16, 30), break_end_time=time(17, 30))
