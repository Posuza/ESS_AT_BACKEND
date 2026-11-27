import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase


SCRIPT = Path(__file__).resolve().parents[2] / "database" / "prefix_attendance_tables.py"
CLEANUP_SCRIPT = Path(__file__).resolve().parents[2] / "database" / "drop_demo_attendance_tables.py"


class TestAttendanceTablePrefix(TestCase):
    def test_renames_attendance_tables_without_changing_core_or_foreign_keys(self):
        with TemporaryDirectory() as temporary:
            database_path = Path(temporary) / "attendance.db"
            with sqlite3.connect(database_path) as database:
                database.executescript("""
                    CREATE TABLE employees (employee_code TEXT PRIMARY KEY);
                    CREATE TABLE authority (auth_id TEXT PRIMARY KEY);
                    CREATE TABLE policies (policy_id INTEGER PRIMARY KEY);
                    CREATE TABLE policy_assignments (
                        assignment_id TEXT PRIMARY KEY,
                        auth_id TEXT REFERENCES authority(auth_id),
                        policy_id INTEGER REFERENCES policies(policy_id)
                    );
                    CREATE TABLE time_record (
                        time_record_id INTEGER PRIMARY KEY,
                        employee_code TEXT REFERENCES employees(employee_code)
                    );
                    CREATE TABLE time_record_image (
                        image_id INTEGER PRIMARY KEY,
                        time_record_id INTEGER REFERENCES time_record(time_record_id)
                    );
                    INSERT INTO employees VALUES ('EMP001');
                    INSERT INTO time_record VALUES (1, 'EMP001');
                    INSERT INTO time_record_image VALUES (1, 1);
                """)

            first = subprocess.run(
                [sys.executable, str(SCRIPT), str(database_path)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("Backup:", first.stdout)
            with sqlite3.connect(database_path) as database:
                names = {
                    row[0] for row in database.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                self.assertIn("employees", names)
                self.assertIn("at_authority", names)
                self.assertIn("at_policy_assignments", names)
                self.assertIn("at_time_record_image", names)
                self.assertNotIn("authority", names)
                self.assertNotIn("time_record", names)
                self.assertEqual(
                    database.execute("PRAGMA foreign_key_check").fetchall(), []
                )
                self.assertEqual(
                    database.execute(
                        "SELECT employee_code FROM at_time_record WHERE time_record_id=1"
                    ).fetchone()[0],
                    "EMP001",
                )
                self.assertEqual(
                    database.execute(
                        "SELECT \"table\" FROM pragma_foreign_key_list('at_time_record_image')"
                    ).fetchone()[0],
                    "at_time_record",
                )

            second = subprocess.run(
                [sys.executable, str(SCRIPT), str(database_path)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("No old attendance tables", second.stdout)

    def test_demo_table_cleanup_preserves_recorded_punches(self):
        with TemporaryDirectory() as temporary:
            database_path = Path(temporary) / "attendance.db"
            with sqlite3.connect(database_path) as database:
                database.executescript("""
                    CREATE TABLE at_time_record (time_record_id INTEGER PRIMARY KEY);
                    CREATE TABLE at_demo_attendance_scenarios (scenario_id TEXT PRIMARY KEY);
                    CREATE TABLE at_demo_roster_profiles (profile_code TEXT PRIMARY KEY);
                    CREATE TABLE at_demo_roster_days (day_id INTEGER PRIMARY KEY);
                    INSERT INTO at_time_record VALUES (17);
                """)
            result = subprocess.run(
                [sys.executable, str(CLEANUP_SCRIPT), str(database_path)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("Backup:", result.stdout)
            with sqlite3.connect(database_path) as database:
                self.assertEqual(database.execute("SELECT time_record_id FROM at_time_record").fetchone()[0], 17)
                self.assertEqual(database.execute(
                    "SELECT count(*) FROM sqlite_master WHERE type='table' AND name LIKE 'at_demo_%'"
                ).fetchone()[0], 0)
            second = subprocess.run(
                [sys.executable, str(CLEANUP_SCRIPT), str(database_path)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("No demo display tables", second.stdout)
