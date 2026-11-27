"""Location creation is open to employees; editing follows creator ownership."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core import get_db
from app.core.db.engine import get_db as wrapped_get_db
from app.core.security.security import create_access_token
from app.main import app


ROOT = Path(__file__).resolve().parents[2]


class TestSiteLocationOwnership(TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        db_path = Path(self.temp.name) / "locations.db"
        with sqlite3.connect(ROOT / "database/guts_ess_dev.db") as source, sqlite3.connect(db_path) as target:
            source.backup(target)
        self.engine = create_engine(f"sqlite:///{db_path}")
        self.sessions = sessionmaker(bind=self.engine)

        def override_db():
            with self.sessions() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[wrapped_get_db] = override_db
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        app.dependency_overrides.clear()
        self.engine.dispose()
        self.temp.cleanup()

    def headers(self, code: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_access_token(code)}"}

    def test_new_location_defaults_to_green_in_database(self) -> None:
        payload = {"location_name": "Default status location", "latitude": 13.7,
                   "longitude": 100.5, "radius_meter": 100, "grace_meter": 0}
        created = self.client.post("/api/site-locations/", json=payload, headers=self.headers("DUS001"))
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["radius_status"], "Green")
        self.assertEqual(created.json()["radius_status_color"], "#16a34a")
        with self.engine.connect() as connection:
            stored = connection.exec_driver_sql(
                "SELECT radius_status FROM at_site_location WHERE location_id = ?",
                (created.json()["location_id"],),
            ).one()
        self.assertEqual(tuple(stored), ("#16a34a-Green",))
        with self.engine.connect() as connection:
            columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(at_site_location)")}
        self.assertNotIn("radius_status_color", columns)

    def test_employee_can_create_and_only_edit_own_location(self) -> None:
        payload = {"location_name": "Employee location", "latitude": 13.7, "longitude": 100.5,
                   "radius_meter": 100, "grace_meter": 0, "is_active": True, "created_by": "ADM001",
                   "remark": "Front gate", "radius_status": "Pending map review",
                   "radius_status_color": "#4f46e5"}
        created = self.client.post("/api/site-locations/", json=payload, headers=self.headers("DUS001"))
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["created_by"], "DUS001")
        self.assertEqual(created.json()["remark"], "Front gate")
        self.assertEqual(created.json()["radius_status"], "Pending map review")
        self.assertEqual(created.json()["radius_status_color"], "#4f46e5")
        with self.engine.connect() as connection:
            stored = connection.exec_driver_sql(
                "SELECT radius_status FROM at_site_location WHERE location_id = ?",
                (created.json()["location_id"],),
            ).scalar_one()
        self.assertEqual(stored, "#4f46e5-Pending map review")
        self.assertEqual(created.json()["location_detail"], "Front gate")
        location_id = created.json()["location_id"]

        own_edit = self.client.patch(f"/api/site-locations/{location_id}",
                                     json={"location_name": "My location", "location_detail": "Side gate",
                                           "remark_status": "Verified", "radius_status_color": "#16a34a",
                                           "updated_by": "ADM001"},
                                     headers=self.headers("DUS001"))
        self.assertEqual(own_edit.status_code, 200, own_edit.text)
        self.assertEqual(own_edit.json()["updated_by"], "DUS001")
        self.assertEqual(own_edit.json()["radius_status"], "Verified")
        self.assertEqual(own_edit.json()["radius_status_color"], "#16a34a")
        with self.engine.connect() as connection:
            stored = connection.exec_driver_sql(
                "SELECT radius_status FROM at_site_location WHERE location_id = ?",
                (location_id,),
            ).scalar_one()
        self.assertEqual(stored, "#16a34a-Verified")
        self.assertEqual(own_edit.json()["remark"], "Side gate")

        other_edit = self.client.patch("/api/site-locations/901", json={"location_name": "Changed"},
                                       headers=self.headers("DUS001"))
        self.assertEqual(other_edit.status_code, 403, other_edit.text)

        hr_edit = self.client.patch(f"/api/site-locations/{location_id}",
                                    json={"location_name": "HR edit"}, headers=self.headers("DHR001"))
        self.assertEqual(hr_edit.status_code, 200, hr_edit.text)
        self.assertEqual(hr_edit.json()["created_by"], "DUS001")

        admin_edit = self.client.patch(f"/api/site-locations/{location_id}",
                                       json={"location_name": "Admin edit"}, headers=self.headers("ADM001"))
        self.assertEqual(admin_edit.status_code, 200, admin_edit.text)
