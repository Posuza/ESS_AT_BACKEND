"""Published roster sessions take precedence in attendance lookup."""
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.services.attendance_schedule import resolve_attendance_plan


class RosterAttendanceResolutionTest(unittest.TestCase):
    def test_selects_punch_shift_and_keeps_session_identity(self):
        source = Path(__file__).resolve().parents[2] / 'database/guts_ess_dev.db'
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'attendance.db'
            with sqlite3.connect(source) as original, sqlite3.connect(target) as copy:
                original.backup(copy)
                copy.row_factory = sqlite3.Row
                first = copy.execute("""SELECT * FROM at_schedule_session
                    WHERE schedule_id=16 AND day_type='WORK' ORDER BY work_date LIMIT 1""").fetchone()
                self.assertIsNotNone(first)
                existing_count = copy.execute('SELECT count(*) FROM at_schedule_session').fetchone()[0]
                columns = [key for key in first.keys() if key != 'session_id']
                values = dict(first)
                values.update(shift_sequence=2,
                    planned_start_at=f"{first['work_date']} 20:00:00",
                    planned_end_at=f"{first['work_date']} 23:00:00")
                copy.execute('INSERT INTO at_schedule_session (' + ','.join(columns) +
                    ') VALUES (' + ','.join(':' + key for key in columns) + ')', values)
                copy.commit()
            engine = create_engine(f'sqlite:///{target}')
            try:
                with Session(engine) as db:
                    day = date.fromisoformat(first['work_date'])
                    early = resolve_attendance_plan(db, first['employee_code'], day, punch_time='08:00:00')
                    late = resolve_attendance_plan(db, first['employee_code'], day, punch_time='20:00:00')
                    self.assertEqual(early.schedule_session_id, first['session_id'])
                    self.assertNotEqual(late.schedule_session_id, early.schedule_session_id)
                    locked = resolve_attendance_plan(db, first['employee_code'], day,
                        session_id=late.schedule_session_id)
                    self.assertEqual(locked.schedule_session_id, late.schedule_session_id)
                    self.assertEqual(db.execute(text('SELECT count(*) FROM at_schedule_session')).scalar(), existing_count + 1)
            finally:
                engine.dispose()


if __name__ == '__main__':
    unittest.main()
