#!/usr/bin/env python3
"""Create at_time_checkout and backfill one historical checkout per attendance row.

  python3 backend/scripts/migrate_checkout_logs.py --sqlite ./guts_ess_dev.db
  python3 backend/scripts/migrate_checkout_logs.py --configured-db

SQLite mode uses only Python's standard library. Configured mode uses SQLAlchemy.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def migrate_sqlite(path: Path) -> tuple[int, int]:
    schema_file = BACKEND_ROOT / "migrations/checkout_records_sqlite.sql"
    with sqlite3.connect(str(path)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(schema_file.read_text(encoding="utf-8"))
        columns = {row[1] for row in db.execute("PRAGMA table_info(at_time_checkout)")}
        mandatory = {"id", "time_record_id", "employee_code", "work_date", "checkout", "image_path", "request_id", "created_by"}
        if not mandatory <= columns:
            raise RuntimeError("Existing checkout table is incompatible: " + ", ".join(sorted(mandatory - columns)))
        assignment_exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='at_assignment'"
        ).fetchone() is not None
        exclude_checkpoint = (
            "AND NOT EXISTS (SELECT 1 FROM at_assignment a WHERE a.time_record_id = r.time_record_id)"
            if assignment_exists else ""
        )
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(f"""
            SELECT r.time_record_id, r.employee_code, r.work_date, r.checkout,
                   r.checkout_location_type, r.checkout_location_id,
                   r.checkout_lat, r.checkout_lng, r.checkout_remark,
                   COALESCE(r.images_checkout_1, r.images_checkout_2),
                   COALESCE(r.updated_by, r.created_by)
            FROM at_time_record r
            WHERE r.checkout IS NOT NULL
              {exclude_checkpoint}
              AND NOT EXISTS (
                 SELECT 1 FROM at_time_checkout c
                 WHERE c.time_record_id = r.time_record_id
              )
            ORDER BY r.time_record_id
        """).fetchall()
        db.executemany("""
            INSERT INTO at_time_checkout (
                time_record_id, employee_code, work_date, checkout,
                checkout_location_type, checkout_location_id,
                checkout_lat, checkout_lng, checkout_remark,
                image_path, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, rows)
        db.commit()
        total = db.execute("SELECT COUNT(*) FROM at_time_checkout").fetchone()[0]
        return total, len(rows)


def migrate_configured() -> tuple[int, int]:
    # Use existing backend dependencies and configured database URL (MySQL or SQLite).
    sys.path.insert(0, str(BACKEND_ROOT))
    from sqlalchemy import inspect, select
    from sqlalchemy.orm import Session
    from app.core.database import engine
    from app.models.time_checkout import TimeCheckout
    from app.models.checkpoint_assignment import CheckpointAssignment
    from app.models.time_record import TimeRecord

    TimeCheckout.__table__.create(bind=engine, checkfirst=True)
    actual = {col["name"] for col in inspect(engine).get_columns("at_time_checkout")}
    expected = {column.name for column in TimeCheckout.__table__.columns}
    if not expected <= actual:
        raise RuntimeError("Existing checkout table has incompatible columns: " + str(sorted(expected - actual)))
    added = 0
    with Session(engine) as db:
        checkpoint_link = select(CheckpointAssignment.assignment_id).where(
            CheckpointAssignment.time_record_id == TimeRecord.time_record_id
        ).exists()
        rows = db.scalars(select(TimeRecord).where(
            TimeRecord.checkout.is_not(None), ~checkpoint_link
        ).order_by(TimeRecord.time_record_id)).all()
        for record in rows:
            existing = db.scalar(select(TimeCheckout.id).where(
                TimeCheckout.time_record_id == record.time_record_id
            ).limit(1))
            if existing is not None:
                continue
            db.add(TimeCheckout(
                time_record_id=record.time_record_id,
                employee_code=record.employee_code,
                work_date=record.work_date,
                checkout=record.checkout,
                checkout_location_type=record.checkout_location_type,
                checkout_location_id=record.checkout_location_id,
                checkout_lat=record.checkout_lat,
                checkout_lng=record.checkout_lng,
                checkout_remark=record.checkout_remark,
                gps_accuracy=None,
                image_path=record.images_checkout_1 or record.images_checkout_2,
                created_by=record.updated_by or record.created_by,
            ))
            added += 1
        db.commit()
        total = db.scalar(select(TimeCheckout.id).order_by(TimeCheckout.id.desc()).limit(1)) or 0
    return total, added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sqlite", type=Path, help="Path to an existing SQLite database")
    group.add_argument("--configured-db", action="store_true", help="Use backend configured DB, including MySQL")
    args = parser.parse_args()
    if args.sqlite is not None:
        path = args.sqlite.expanduser().resolve()
        if not path.is_file():
            parser.error(f"SQLite file not found: {path}")
        total, added = migrate_sqlite(path)
    else:
        total, added = migrate_configured()
    print(f"Checkout log ready. Rows: {total}; older checkouts backfilled this run: {added}")


if __name__ == "__main__":
    main()
