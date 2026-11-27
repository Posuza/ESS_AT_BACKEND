"""Each readiness submission is preserved; the latest one controls the day."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import sessionmaker

from app.models.employees import Employees
from app.models.work_readiness import WorkReadiness
from app.services.work_readiness import is_ready_for_work_date, set_readiness
from app.services.work_readiness_list import build_readiness_day_detail, build_readiness_list, visible_peers


class TestWorkReadinessHistory(TestCase):
    def test_day_detail_includes_history_and_only_authorized_attendance(self) -> None:
        work_date = date(2026, 11, 3)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "readiness.db"
            source = Path(__file__).resolve().parents[2] / "database/guts_ess_dev.db"
            with sqlite3.connect(source) as original, sqlite3.connect(path) as target:
                original.backup(target)
            engine = create_engine(f"sqlite:///{path}")
            sessions = sessionmaker(bind=engine)
            try:
                with sessions() as db:
                    db.execute(delete(WorkReadiness).where(
                        WorkReadiness.employee_code == "DHR001",
                        WorkReadiness.work_date == work_date,
                    ))
                    db.add_all([
                        WorkReadiness(employee_code="DHR001", work_date=work_date, status="NOT_READY", remark="ทดสอบเหตุผล", created_by="DHR001", created_at=datetime(2026, 11, 3, 8, 0)),
                        WorkReadiness(employee_code="DHR001", work_date=work_date, status="READY", remark=None, created_by="DHR001", created_at=datetime(2026, 11, 3, 8, 5)),
                    ])
                    db.commit()

                    detail = build_readiness_day_detail(db, "DHR001", work_date, attendance_access=True)
                    self.assertEqual([event["status"] for event in detail["readiness_events"]], ["READY", "NOT_READY"])
                    self.assertEqual(detail["readiness_events"][1]["remark"], "ทดสอบเหตุผล")
                    self.assertIn(880025, {record["time_record_id"] for record in detail["attendance_records"]})

                    protected = build_readiness_day_detail(db, "DHR001", work_date, attendance_access=False)
                    self.assertFalse(protected["attendance_access"])
                    self.assertEqual(protected["attendance_records"], [])
            finally:
                engine.dispose()

    def test_submissions_append_and_latest_status_controls_checkin_and_list(self) -> None:
        work_date = date(2026, 11, 6)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "readiness.db"
            source = Path(__file__).resolve().parents[2] / "database/guts_ess_dev.db"
            with sqlite3.connect(source) as original, sqlite3.connect(path) as target:
                original.backup(target)
            engine = create_engine(f"sqlite:///{path}")
            sessions = sessionmaker(bind=engine)
            try:
                with sessions() as db:
                    db.execute(delete(WorkReadiness).where(
                        WorkReadiness.employee_code == "622057",
                        WorkReadiness.work_date == work_date,
                    ))
                    db.commit()
                    actor = db.get(Employees, "622057")
                    self.assertIsNotNone(actor)
                    visible = visible_peers(db, actor, only_actor=True)

                    for minute, status, remark in (
                        (0, "READY", None),
                        (1, "NOT_READY", "ยังไม่พร้อม"),
                        (2, "READY", None),
                        (3, "READY", None),
                    ):
                        response = set_readiness(
                            db, "622057", status=status, remark=remark,
                            now=datetime(2026, 11, 6, 8, minute),
                        )
                        self.assertEqual(response["status"], status)
                        self.assertEqual(is_ready_for_work_date(db, "622057", work_date), status == "READY")
                        listed = build_readiness_list(db, visible, work_date=work_date)["employees"][0]
                        self.assertEqual(listed["status"], status)
                        self.assertEqual(listed["remark"], remark)

                    rows = db.scalars(select(WorkReadiness).where(
                        WorkReadiness.employee_code == "622057",
                        WorkReadiness.work_date == work_date,
                    ).order_by(WorkReadiness.readiness_id)).all()
                    self.assertEqual([row.status for row in rows], ["READY", "NOT_READY", "READY", "READY"])
                    self.assertEqual(rows[1].remark, "ยังไม่พร้อม")
                    self.assertEqual([row.updated_at for row in rows], [None] * 4)
            finally:
                engine.dispose()
