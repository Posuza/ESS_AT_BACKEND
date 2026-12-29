"""SQLite maintenance: clear the obsolete usage lock only on independent leave.

Stop the backend first. Dry run by default; pass --apply to back up and update.
Attendance, shift history, master shifts, and structural adjustment flags are untouched.
"""
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

TABLE = "at_emp_shift_adjustment"
# Do not touch a leave with a destination or a structural adjustment linked to its
# calendar date (including an inbound swap from another date).
ELIGIBLE = """
adjustment_type = 'LEAVE' AND is_used = 1 AND to_calendar_item_code IS NULL
AND NOT EXISTS (
    SELECT 1 FROM at_emp_shift_adjustment AS sibling
    WHERE sibling.assignment_code = at_emp_shift_adjustment.assignment_code
      AND sibling.adjustment_type <> 'LEAVE'
      AND (sibling.from_calendar_item_code = at_emp_shift_adjustment.from_calendar_item_code
           OR sibling.to_calendar_item_code = at_emp_shift_adjustment.from_calendar_item_code)
)
"""

def normalize(path: Path, apply: bool = False):
    path = path.expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError("Database path is not a file")
    uri = path.as_uri() + ("?mode=rw" if apply else "?mode=ro")
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        if apply:
            conn.execute("BEGIN IMMEDIATE")
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({TABLE})")}
        if "is_used" not in columns and {"adjustment_type","assignment_code","from_calendar_item_code"} <= columns:
            print("Column already removed; no normalization needed.")
            return 0
        required = {"adjustment_type", "is_used", "assignment_code",
                    "from_calendar_item_code", "to_calendar_item_code"}
        if not required <= columns:
            raise ValueError(f"Unexpected schema in {TABLE}: missing {required - columns}")
        count = conn.execute(f"SELECT COUNT(*) FROM {TABLE} WHERE {ELIGIBLE}").fetchone()[0]
        print(f"Database: {path}")
        print(f"Independent leave flags to normalize: {count}")
        if not apply:
            print("DRY RUN: no data changed. Pass --apply to update.")
            return count
        if count == 0:
            conn.rollback()
            print("No update needed.")
            return 0
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Database quick_check failed; no changes applied")
        # A separate read connection backs up the last committed state while
        # BEGIN IMMEDIATE prevents another writer from changing the candidates.
        backup = path.with_name(f"{path.stem}.before_leave_usage_{datetime.now():%Y%m%d_%H%M%S_%f}{path.suffix}")
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as source:
            with sqlite3.connect(backup) as target:
                source.backup(target)
                if target.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("Backup quick_check failed; no changes applied")
        print(f"Backup: {backup}")
        result = conn.execute(f"UPDATE {TABLE} SET is_used=0 WHERE {ELIGIBLE}")
        if result.rowcount != count:
            raise RuntimeError("Candidate count changed; rolling back")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Database quick_check failed after update; rolling back")
        conn.commit()
        print(f"Updated {count} flags. No history or attendance records changed.")
        return count
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Existing SQLite database file")
    parser.add_argument("--apply", action="store_true", help="Back up and commit the update")
    args = parser.parse_args()
    normalize(args.database, args.apply)

if __name__ == "__main__":
    main()
