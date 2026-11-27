"""Readiness submissions require a working shift for either status."""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.services.work_readiness import set_readiness


ROOT = Path(__file__).resolve().parents[2]


class TestWorkReadinessScheduleGate(TestCase):
    def test_no_schedule_rejects_ready_and_not_ready(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "readiness.db"
            with sqlite3.connect(ROOT / "database/guts_ess_dev.db") as source, sqlite3.connect(path) as target:
                source.backup(target)
            engine = create_engine(f"sqlite:///{path}")
            sessions = sessionmaker(bind=engine)
            try:
                with sessions() as db:
                    for status in ("READY", "NOT_READY"):
                        with self.subTest(status=status), self.assertRaises(HTTPException) as raised:
                            set_readiness(
                                db, "DHR001", status=status,
                                remark="ไม่มีตารางงาน" if status == "NOT_READY" else None,
                                now=datetime(2026, 11, 12, 10, 0),
                            )
                        self.assertEqual(raised.exception.status_code, 409)
                        self.assertIn("ไม่มีตารางกะทำงาน", raised.exception.detail)
            finally:
                engine.dispose()
