"""Team scheduling writes cannot mutate a peer's or another team's data."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.api.endpoints.team_schedules import check_assignment, check_schedule, check_shift, create_assignment


class TestTeamScheduleScope(TestCase):
    def setUp(self) -> None:
        self.actor = SimpleNamespace(employee_code="MGR001")
        self.db = Mock()
        self.db.scalars.return_value.all.return_value = []

    @patch("app.api.endpoints.team_schedules.team_codes", return_value={"MGR001", "STAFF1"})
    def test_other_team_assignment_is_rejected(self, _codes: Mock) -> None:
        self.db.get.return_value = SimpleNamespace(target_scope="EMPLOYEE", target_id="OUTSIDE")
        with self.assertRaises(HTTPException) as error:
            check_assignment(self.db, self.actor, 10)
        self.assertEqual(error.exception.status_code, 403)

    @patch("app.api.endpoints.team_schedules.team_codes", return_value={"MGR001", "STAFF1"})
    def test_team_assignment_is_allowed(self, _codes: Mock) -> None:
        assignment = SimpleNamespace(target_scope="EMPLOYEE", target_id="STAFF1")
        self.db.get.return_value = assignment
        self.assertIs(check_assignment(self.db, self.actor, 10), assignment)

    def test_peer_schedule_is_not_editable(self) -> None:
        self.db.get.return_value = SimpleNamespace(created_by="OTHER")
        with self.assertRaises(HTTPException) as error:
            check_schedule(self.db, self.actor, 20)
        self.assertEqual(error.exception.status_code, 403)

    @patch("app.api.endpoints.team_schedules.team_codes", return_value={"MGR001", "STAFF1"})
    def test_shared_schedule_is_not_editable(self, _codes: Mock) -> None:
        self.db.get.return_value = SimpleNamespace(created_by="MGR001")
        self.db.scalars.return_value.all.return_value = [SimpleNamespace(target_scope="EMPLOYEE", target_id="OUTSIDE")]
        with self.assertRaises(HTTPException) as error:
            check_schedule(self.db, self.actor, 20)
        self.assertEqual(error.exception.status_code, 403)

    @patch("app.api.endpoints.team_schedules.check_assignment", side_effect=HTTPException(403, "Outside team"))
    def test_shift_used_by_other_team_override_is_not_editable(self, _check: Mock) -> None:
        self.db.get.return_value = SimpleNamespace(created_by="MGR001")
        self.db.scalars.return_value.all.side_effect = [[], [50]]
        with self.assertRaises(HTTPException) as error:
            check_shift(self.db, self.actor, 30)
        self.assertEqual(error.exception.status_code, 403)

    @patch("app.api.endpoints.team_schedules.team_codes", return_value={"MGR001", "STAFF1"})
    @patch("app.api.endpoints.team_schedules.scheduling.create_schedule_assignment")
    def test_create_assignment_rejects_outside_employee(self, create: Mock, _codes: Mock) -> None:
        payload = SimpleNamespace(target_scope="EMPLOYEE", target_id="OUTSIDE")
        with self.assertRaises(HTTPException) as error:
            create_assignment(payload, self.db, self.actor)
        self.assertEqual(error.exception.status_code, 403)
        create.assert_not_called()
