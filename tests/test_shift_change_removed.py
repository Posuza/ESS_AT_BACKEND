from unittest import TestCase

from app.main import app


class TestShiftChangeRemoved(TestCase):
    def test_shift_change_routes_removed_but_shifts_remain(self):
        paths = {route.path for route in app.routes}
        self.assertFalse(any(path.startswith("/api/shift-changes") for path in paths))
        self.assertIn("/api/shifts/", paths)
