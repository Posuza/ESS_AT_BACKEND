import sqlite3
from scripts.normalize_independent_leave_usage import normalize


def test_only_independent_leave_flags_are_normalized(tmp_path):
    db = tmp_path / "attendance.db"
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE at_emp_shift_adjustment (
            adjustment_code TEXT PRIMARY KEY, assignment_code TEXT,
            adjustment_type TEXT, from_calendar_item_code TEXT,
            to_calendar_item_code TEXT, is_used INTEGER)""")
        conn.execute("CREATE TABLE at_emp_shift_log (history TEXT)")
        conn.execute("INSERT INTO at_emp_shift_log VALUES ('immutable history')")
        records = [
            ("L1", "A1", "LEAVE", "CI1", None, 1),
            ("L2", "A1", "LEAVE", "CI2", None, 1),
            ("L3", "A1", "LEAVE", "CI3", None, 1),
            ("L4", "A2", "LEAVE", "CI2", None, 1),
            ("S1", "A1", "DAY_SWAP", "CI2", "CI3", 1),
            ("O1", "A1", "OT_ADD", "CI4", "CI4", 1),
            ("L5", "A1", "LEAVE", "CI5", None, 0),
            ("L6", "A1", "LEAVE", "CI6", "CI7", 1),
        ]
        conn.executemany("INSERT INTO at_emp_shift_adjustment VALUES (?,?,?,?,?,?)", records)

    def flags(path):
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT history FROM at_emp_shift_log").fetchall() == [("immutable history",)]
            return dict(conn.execute("SELECT adjustment_code,is_used FROM at_emp_shift_adjustment"))

    expected = {row[0]: row[-1] for row in records}
    assert normalize(db) == 2
    assert flags(db) == expected
    assert not list(tmp_path.glob("*.before_leave_usage*"))
    assert normalize(db, apply=True) == 2
    backups = list(tmp_path.glob("*.before_leave_usage*"))
    assert len(backups) == 1 and flags(backups[0]) == expected
    assert flags(db) == {**expected, "L1": 0, "L4": 0}
    assert normalize(db, apply=True) == 0
