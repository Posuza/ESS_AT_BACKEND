from datetime import datetime, timedelta
from unittest.mock import patch
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, String, insert
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.models.location_redesign import regular, unassigned
import unittest

from app.services.location_authorization import authorization_status, punch_location_type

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
