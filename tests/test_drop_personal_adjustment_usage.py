import sqlite3
from scripts.drop_personal_adjustment_usage import migrate


def test_drop_only_adjustment_usage_flag(tmp_path):
    path=tmp_path/"db.sqlite"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
        CREATE TABLE at_emp_shift_adjustment (
            adjustment_code TEXT PRIMARY KEY, assignment_code TEXT,
            adjustment_type TEXT, from_calendar_item_code TEXT,
            is_used INTEGER NOT NULL DEFAULT 0 CHECK(is_used IN (0,1)), reason TEXT);
        CREATE INDEX ix_adj ON at_emp_shift_adjustment(assignment_code,from_calendar_item_code);
        CREATE TABLE at_group_shift (code TEXT PRIMARY KEY,is_used INTEGER);
        CREATE TABLE at_emp_shift_log (history TEXT);
        CREATE TRIGGER history_append_only BEFORE UPDATE ON at_emp_shift_log
        BEGIN SELECT RAISE(ABORT,'append-only'); END;
        INSERT INTO at_emp_shift_adjustment VALUES ('ADJ1','A1','TIME_SWAP','CI1',1,'reason');
        INSERT INTO at_group_shift VALUES ('S1',1);
        INSERT INTO at_emp_shift_log VALUES ('history');
        """)
    assert migrate(path) is False
    assert migrate(path,True) is True
    assert migrate(path,True) is False
    backups=list(tmp_path.glob("*.before_drop_adjustment_usage*"))
    assert len(backups)==1
    with sqlite3.connect(backups[0]) as conn:
        assert conn.execute("SELECT is_used FROM at_emp_shift_adjustment").fetchone()==(1,)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT * FROM at_emp_shift_adjustment").fetchone()==("ADJ1","A1","TIME_SWAP","CI1","reason")
        assert conn.execute("SELECT is_used FROM at_group_shift").fetchone()==(1,)
        assert conn.execute("SELECT * FROM at_emp_shift_log").fetchone()==("history",)
        assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name IN ('ix_adj','history_append_only')").fetchone()==(2,)
