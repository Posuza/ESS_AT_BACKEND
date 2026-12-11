from datetime import datetime, timedelta
from unittest.mock import patch
import unittest

from app.services.location_authorization import authorization_status, punch_location_type

class LocationAuthorizationTests(unittest.TestCase):
    def test_status(self):
        now = datetime(2026, 12, 11, 10)
        self.assertEqual(authorization_status({"is_active":1,"effective_from":now-timedelta(days=2),"effective_to":now+timedelta(seconds=1)},now),"ACTIVE")
        self.assertEqual(authorization_status({"is_active":1,"effective_from":now-timedelta(days=2),"effective_to":now-timedelta(seconds=1)},now),"EXPIRED")
        self.assertEqual(authorization_status({"is_active":0,"effective_from":now-timedelta(days=2),"effective_to":now+timedelta(days=1)},now),"CANCELLED")

    @patch("app.services.location_authorization.uses_direct_locations", return_value=True)
    def test_selected_location_does_not_bypass_geofence(self, direct):
        self.assertEqual(punch_location_type(None,"123456","UNSPECIFIED",5),"GROUP_ASSIGNMENT")
        self.assertEqual(punch_location_type(None,"123456","SPECIFIED",5),"SPECIFIED")

    @patch("app.services.location_authorization.uses_direct_locations", return_value=False)
    def test_legacy_schema_unchanged(self, direct):
        self.assertEqual(punch_location_type(None,"123456","UNSPECIFIED",None),"UNSPECIFIED")
