"""Remove the retired personal-adjustment flag from an existing SQLite DB.

Stop the backend (and any other writers) first. Dry run by default. --apply
takes a verified backup, drops only at_emp_shift_adjustment.is_used, and
rolls back if the remaining row count or database integrity changes.
"""
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

TABLE = "at_emp_shift_adjustment"


def migrate(path: Path, apply=False):
    path = path.expanduser().resolve(strict=True)
    uri = path.as_uri()
    conn = sqlite3.connect(uri + ("?mode=rw" if apply else "?mode=ro"), uri=True, timeout=10)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        if apply:
            conn.execute("BEGIN IMMEDIATE")
        columns = [row[1] for row in conn.execute(f"PRAGMA table_info({TABLE})")]
        if not {"adjustment_code","assignment_code","adjustment_type","from_calendar_item_code"} <= set(columns):
            raise ValueError(f"Unexpected or missing {TABLE} schema")
        count = conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0]
        print(f"Database: {path}\nAdjustment records: {count}")
        if "is_used" not in columns:
            print("Column already absent; no update needed.")
            return False
        print(f"Column to remove: {TABLE}.is_used")
        if not apply:
            print("DRY RUN: no database change. Pass --apply to migrate.")
            return False
        if sqlite3.sqlite_version_info < (3, 35, 0):
            raise RuntimeError("SQLite 3.35 or newer is required; use a newer Python/SQLite")
        if conn.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
            raise RuntimeError("Database integrity check failed")
        backup = path.with_name(f"{path.stem}.before_drop_adjustment_usage_{datetime.now():%Y%m%d_%H%M%S_%f}{path.suffix}")
        # Keep other writers out until the pre-migration image is backed up.
        source=sqlite3.connect(uri+"?mode=ro",uri=True)
        target=sqlite3.connect(backup)
        try:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
                raise RuntimeError("Backup integrity check failed")
        finally:
            target.close()
            source.close()
        print(f"Backup: {backup}")
        conn.execute(f"ALTER TABLE {TABLE} DROP COLUMN is_used")
        remaining=[row[1] for row in conn.execute(f"PRAGMA table_info({TABLE})")]
        if remaining!=[name for name in columns if name!="is_used"] or conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0]!=count:
            raise RuntimeError("Unexpected schema or row-count change")
        if conn.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
            raise RuntimeError("Post-migration integrity check failed")
        conn.commit()
        print(f"Removed only {TABLE}.is_used; preserved {count} adjustment records.")
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database",type=Path)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    migrate(args.database,args.apply)
