"""Replace numeric site IDs in at_location_assignment with immutable SL codes.

Run against a stopped SQLite database: python3 app/scripts/migrate_location_assignments_to_codes.py path/to/database.db
The script creates a timestamped SQLite backup before changing the schema.
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path


def migrate(path: Path) -> None:
    if not path.is_file():
        raise SystemExit(f"Database not found: {path}")
    db = sqlite3.connect(path)
    try:
        columns = {row[1] for row in db.execute("PRAGMA table_info(at_location_assignment)")}
        if "location_code" in columns and "location_id" not in columns:
            print("Already migrated")
            return
        if "location_id" not in columns:
            raise RuntimeError("Unexpected at_location_assignment schema")
        unresolved = db.execute("""SELECT COUNT(*) FROM at_location_assignment a
            LEFT JOIN at_site_location s ON s.location_id=a.location_id
            WHERE s.location_code IS NULL OR trim(s.location_code)=''""").fetchone()[0]
        if unresolved:
            raise RuntimeError(f"{unresolved} assignments have no site code; database unchanged")
        backup = path.with_name(path.name + ".before-location-codes-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".bak")
        with sqlite3.connect(backup) as copy:
            db.backup(copy)
        db.execute("BEGIN IMMEDIATE")
        definition = """CREATE TABLE {table} (
            assignment_code TEXT NOT NULL,
            group_code TEXT NOT NULL,
            location_code TEXT NOT NULL REFERENCES at_site_location(location_code),
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL CHECK(end_date>=start_date),
            status TEXT NOT NULL DEFAULT 'NORMAL' CHECK(status IN ('NORMAL','ABNORMAL')),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
            is_deleted INTEGER NOT NULL DEFAULT 0 CHECK(is_deleted IN (0,1) AND NOT(is_active=1 AND is_deleted=1)),
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_by TEXT,
            updated_at TEXT,
            employee_snapshot TEXT NOT NULL CHECK(json_valid(employee_snapshot) AND json_type(employee_snapshot)='array'),
            PRIMARY KEY(assignment_code,location_code)
        )"""
        db.execute(definition.format(table="at_location_assignment_new"))
        db.execute("""INSERT INTO at_location_assignment_new
            SELECT a.assignment_code,a.group_code,s.location_code,a.start_date,a.end_date,
                   a.status,a.is_active,a.is_deleted,a.created_by,a.created_at,a.updated_by,
                   a.updated_at,a.employee_snapshot
            FROM at_location_assignment a JOIN at_site_location s ON s.location_id=a.location_id""")
        old_count = db.execute("SELECT COUNT(*) FROM at_location_assignment").fetchone()[0]
        new_count = db.execute("SELECT COUNT(*) FROM at_location_assignment_new").fetchone()[0]
        if old_count != new_count:
            raise RuntimeError("Assignment row count changed; rolling back")
        db.execute("DROP TABLE at_location_assignment")
        # A legacy trigger elsewhere in this database refers to a removed table;
        # SQLite validates it during ALTER TABLE RENAME. Rebuild without renaming.
        db.execute(definition.format(table="at_location_assignment"))
        db.execute("INSERT INTO at_location_assignment SELECT * FROM at_location_assignment_new")
        db.execute("DROP TABLE at_location_assignment_new")
        db.execute("CREATE INDEX ix_reduced_assignment_dates ON at_location_assignment(start_date,end_date,is_active,is_deleted)")
        db.commit()
        print(f"Migrated {new_count} rows; backup: {backup}")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: migrate_location_assignments_to_codes.py DATABASE.db")
    migrate(Path(sys.argv[1]))
