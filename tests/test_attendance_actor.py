from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi import HTTPException
from starlette.requests import Request

from app.api.endpoints.user.time_record import (
    create_time_record,
    get_time_record_by_id,
    get_time_records,
    update_time_record,
)
from app.core.security.request_actor import extract_actor_employee_code
from app.core.security.security import create_access_token


class TestAttendanceActor(TestCase):
    def setUp(self):
        self.employee = SimpleNamespace(employee_code="036259")
        self.database = Mock()

    def test_signed_token_is_required(self):
        for headers in (
            [(b"authorization", b"Bearer 036259")],
            [(b"x-employee-code", b"036259")],
            [],
        ):
            with self.subTest(headers=headers):
                request = Request({"type": "http", "headers": headers})
                with self.assertRaises(HTTPException) as error:
                    extract_actor_employee_code(request)
                self.assertEqual(error.exception.status_code, 401)

        token = create_access_token("036259")
        request = Request({
            "type": "http",
            "headers": [(b"authorization", f"Bearer {token}".encode())],
        })
        self.assertEqual(extract_actor_employee_code(request), "036259")

    @patch("app.api.endpoints.user.time_record.TimeRecordService.create_time_record")
    def test_checkin_rejects_forged_employee_or_creator(self, create):
        for employee_code, created_by in (
            ("ADM001", "036259"),
            ("036259", "ADM001"),
        ):
            with self.subTest(employee_code=employee_code, created_by=created_by):
                payload = SimpleNamespace(employee_code=employee_code, created_by=created_by)
                with self.assertRaises(HTTPException) as error:
                    create_time_record(payload, self.database, self.employee)
                self.assertEqual(error.exception.status_code, 403)
        create.assert_not_called()

    @patch("app.api.endpoints.user.time_record.TimeRecordService.get_time_records")
    def test_list_is_limited_to_current_employee(self, list_records):
        list_records.return_value = []
        get_time_records(
            skip=0, limit=20, employee_code=None, work_date=None,
            db=self.database, current_employee=self.employee,
        )
        self.assertEqual(list_records.call_args.kwargs["employee_code"], "036259")

        with self.assertRaises(HTTPException) as error:
            get_time_records(
                skip=0, limit=20, employee_code="ADM001", work_date=None,
                db=self.database, current_employee=self.employee,
            )
        self.assertEqual(error.exception.status_code, 403)

    @patch("app.api.endpoints.user.time_record.TimeRecordService.get_time_record_by_id")
    def test_record_by_id_rejects_other_owner(self, get_record):
        get_record.return_value = SimpleNamespace(employee_code="ADM001")
        with self.assertRaises(HTTPException) as error:
            get_time_record_by_id(1, self.database, self.employee)
        self.assertEqual(error.exception.status_code, 403)

    @patch("app.api.endpoints.user.time_record.TimeRecordService.update_time_record")
    def test_checkout_rejects_forged_updater(self, update):
        payload = SimpleNamespace(updated_by="ADM001")
        with self.assertRaises(HTTPException) as error:
            update_time_record(payload, 1, self.database, self.employee)
        self.assertEqual(error.exception.status_code, 403)
        update.assert_not_called()
