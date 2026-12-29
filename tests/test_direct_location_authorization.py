from datetime import datetime, timedelta
from unittest.mock import patch
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, String, insert
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.models.location_redesign import regular, unassigned
import unittest

from app.services.location_authorization import authorization_status, direct_location_payloads, punch_location_type

class LocationAuthorizationTests(unittest.TestCase):
    def test_status(self):
        now = datetime(2026, 12, 11, 10)
        self.assertEqual(authorization_status({"is_active":1,"effective_from":now-timedelta(days=2),"effective_to":now+timedelta(seconds=1)},now),"ACTIVE")
        self.assertEqual(authorization_status({"is_active":1,"effective_from":now-timedelta(days=2),"effective_to":now-timedelta(seconds=1)},now),"EXPIRED")
        self.assertEqual(authorization_status({"is_active":0,"effective_from":now-timedelta(days=2),"effective_to":now+timedelta(days=1)},now),"CANCELLED")

    def test_selected_location_does_not_bypass_geofence(self):
        engine = create_engine("sqlite://")
        metadata = MetaData()
        assignments = regular.to_metadata(metadata)
        unassigned.to_metadata(metadata)
        sites = Table("at_site_location", metadata,
                      Column("location_id", Integer, primary_key=True),
                      Column("location_code", String(32)),
                      Column("is_active", Integer))
        try:
            metadata.create_all(engine)
            with Session(engine) as db:
                db.execute(insert(sites), [
                    dict(location_id=5, location_code="SL5", is_active=1),
                    dict(location_id=6, location_code="SL6", is_active=1),
                    dict(location_id=7, location_code="SL7", is_active=0)])
                db.execute(insert(assignments), [
                    dict(assignment_code="LA1", employee_code="123456", location_code="SL5", created_by="123456", is_active=1),
                    dict(assignment_code="LA2", employee_code="123456", location_code="SL7", created_by="123456", is_active=1)])
                for planned in ("UNSPECIFIED", "SPECIFIED", "GROUP_ASSIGNMENT"):
                    self.assertEqual(punch_location_type(db, "123456", planned, 5), "GROUP_ASSIGNMENT")
                self.assertEqual(punch_location_type(db, "123456", "SPECIFIED", None), "GROUP_ASSIGNMENT")
                for selected in (6, 7):
                    with self.assertRaises(HTTPException) as error:
                        punch_location_type(db, "123456", "UNSPECIFIED", selected)
                    self.assertEqual(error.exception.status_code, 403)
        finally:
            engine.dispose()

    @patch("app.services.location_authorization.uses_direct_locations", return_value=False)
    def test_legacy_schema_fails_closed(self, direct):
        with self.assertRaises(HTTPException) as error:
            punch_location_type(None, "123456", "UNSPECIFIED", None)
        self.assertEqual(error.exception.status_code, 503)

    def test_unrestricted_context_requires_current_employee_grant(self):
        engine = create_engine("sqlite://")
        metadata = MetaData()
        regular.to_metadata(metadata)
        grants = unassigned.to_metadata(metadata)
        now = datetime(2026, 12, 29, 14)
        try:
            metadata.create_all(engine)
            with Session(engine) as db:
                for code, emp, active, start, end in [
                    ("active", "123456", 1, -1, 1),
                    ("expired", "234567", 1, -2, -1),
                    ("upcoming", "345678", 1, 1, 2),
                    ("cancelled", "456789", 0, -1, 1),
                ]:
                    db.execute(insert(grants), dict(
                        unassigned_location_code=code, employee_code=emp,
                        effective_from=now+timedelta(hours=start),
                        effective_to=now+timedelta(hours=end),
                        is_active=active, created_by="123456", reason="test",
                    ))
                with patch("app.services.location_authorization.now_bangkok", return_value=now), \
                     patch("app.services.attendance_group_gate.permitted_group_sites", return_value=[]):
                    rows = direct_location_payloads(db, "123456", now.date())
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["location_type"], "UNSPECIFIED")
                    self.assertIsNone(rows[0]["location_id"])
                    self.assertEqual(rows[0]["allowed_actions"], ["CHECKIN", "CHECKOUT"])
                    self.assertEqual(rows[0]["temporary_permission"], {
                        "code": "active",
                        "reason": "test",
                        "effective_from": (now-timedelta(hours=1)).isoformat(),
                        "effective_to": (now+timedelta(hours=1)).isoformat(),
                    })
                    self.assertEqual(punch_location_type(db, "123456", "GROUP_ASSIGNMENT", None), "UNSPECIFIED")
                    from types import SimpleNamespace
                    site = SimpleNamespace(location_id=5, location_name="HQ", latitude=13.7,
                                           longitude=100.5, radius_meter=100, grace_meter=0, location_detail=None)
                    with patch("app.services.attendance_group_gate.permitted_group_sites", return_value=[site]):
                        both = direct_location_payloads(db, "123456", now.date())
                        self.assertEqual([row["location_type"] for row in both], ["GROUP_ASSIGNMENT", "UNSPECIFIED"])
                        self.assertEqual(both[0]["location_id"], 5)
                        self.assertEqual(both[0]["allowed_actions"], ["CHECKIN", "CHECKOUT"])
                        expired = direct_location_payloads(db, "234567", now.date())
                        self.assertEqual(len(expired), 1)
                        self.assertEqual(expired[0]["location_type"], "GROUP_ASSIGNMENT")
                        self.assertNotIn("temporary_permission", expired[0])
                    for emp in ("234567", "345678", "456789", "567890"):
                        self.assertEqual(direct_location_payloads(db, emp, now.date()), [])
        finally:
            engine.dispose()
