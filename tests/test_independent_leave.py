"""Regression tests for independent leave recording and reporting."""
import unittest
from datetime import date, datetime, time
from types import SimpleNamespace
from app.services.scheduling.leave_records import apply_leave_records, independent_leave_day, leave_only_session
from app.services.attendance_report_status import attendance_flags

DAY=date(2027,1,4)
def interval(a,b):
    return {"start_at":f"{DAY}T{a}:00","end_at":f"{DAY}T{b}:00"}
MASTER=[interval("08:00","17:00")]

def leave(a,b,code="ADJ1"):
    p=interval(a,b)
    return {"adjustment_code":code,"adjustment_type":"LEAVE","from_start_at":p["start_at"],"from_end_at":p["end_at"]}

class LeaveTests(unittest.TestCase):
    def test_early_leave(self):
        work,codes,covered=apply_leave_records(MASTER,[leave("13:00","17:00")])
        self.assertEqual(work,[interval("08:00","13:00")])
        self.assertEqual(codes,["ADJ1"])
        self.assertEqual(covered,[interval("13:00","17:00")])
        self.assertEqual(MASTER,[interval("08:00","17:00")])

    def test_off_day_and_changed_master(self):
        entry=leave("13:00","17:00")
        self.assertEqual(apply_leave_records([],[entry]),([],[],[]))
        half=[interval("08:00","15:00")]
        self.assertEqual(apply_leave_records(half,[entry]),(half,[],[]))
        self.assertEqual(apply_leave_records(MASTER,[entry])[1],["ADJ1"])

    def test_full_and_duplicate_coverage(self):
        self.assertEqual(apply_leave_records(MASTER,[leave("08:00","17:00")])[0],[])
        work,codes,covered=apply_leave_records(MASTER,[leave("12:00","15:00"),leave("14:00","17:00","ADJ2")])
        self.assertEqual(work,[interval("08:00","12:00")])
        self.assertEqual(covered,[interval("12:00","17:00")])

    def test_structural_dependencies_stay_protected(self):
        self.assertTrue(independent_leave_day([]))
        self.assertTrue(leave_only_session({"base_work_periods":MASTER,"adjustments":[leave("12:00","15:00")]}))
        self.assertFalse(leave_only_session({"base_work_periods":MASTER,"adjustments":[{"adjustment_type":"TIME_SWAP"}]}))
        self.assertFalse(leave_only_session({"adjustment_codes":["ADJ1"]}))

    def test_report_early_excused_not_punch_mutation(self):
        shift=SimpleNamespace(start_time=time(8),end_time=time(17),crosses_midnight=False,grace_in_minutes=0,grace_out_minutes=0)
        checkin,checkout="08:00","13:05"
        args=dict(work_date=DAY,shift=shift,checkin=checkin,checkout=checkout,now=datetime(2027,1,5))
        self.assertEqual(attendance_flags(**args)[2],235)
        self.assertEqual(attendance_flags(**args,expected_work_periods=[interval("08:00","13:00")]),(["ON_TIME"],0,0))
        self.assertEqual(attendance_flags(**args,expected_work_periods=MASTER)[2],235)

    def test_middle_leave_does_not_count_as_late_or_early(self):
        shift=SimpleNamespace(start_time=time(8),end_time=time(17),crosses_midnight=False,grace_in_minutes=0,grace_out_minutes=0)
        work=[interval("08:00","10:00"),interval("14:00","17:00")]
        flags,late,early=attendance_flags(work_date=DAY,shift=shift,checkin="12:00",checkout="15:00",expected_work_periods=work)
        self.assertEqual((late,early),(120,120))
        self.assertIn("LATE",flags)

    def test_full_leave_no_absence_but_real_open_punch_still_flagged(self):
        shift=SimpleNamespace(start_time=time(8),end_time=time(17),crosses_midnight=False,grace_in_minutes=0,grace_out_minutes=0)
        args=dict(work_date=DAY,shift=shift,checkout=None,expected_work_periods=[],now=datetime(2027,1,5))
        self.assertEqual(attendance_flags(**args,checkin=None),([],0,0))
        self.assertIn("MISSING_CHECKOUT",attendance_flags(**args,checkin="08:00")[0])


if __name__=="__main__":
    unittest.main()
