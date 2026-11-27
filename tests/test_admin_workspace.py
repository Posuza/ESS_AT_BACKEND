from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from fastapi import HTTPException
from starlette.requests import Request

from app.api.endpoints.admin.admin_workspace import require_admin
from app.core.security.request_actor import extract_actor_employee_code
from app.core.security.security import create_access_token
from app.models.employees import Employees
from app.models.roles import Role


class TestAdminWorkspaceAccess(TestCase):
    def setUp(self):
        self.database = Mock()
        self.employee = SimpleNamespace(employee_code="ADM001", role_id=1, is_active=True)
        self.role = SimpleNamespace(role_name="Super Admin")
        self.database.get.side_effect = lambda model, key: (
            self.employee if model is Employees else self.role if model is Role else None
        )
        self.authorization = f"Bearer {create_access_token('ADM001')}"

    def test_admin_token_is_accepted(self):
        self.assertIs(require_admin(self.authorization, self.database), self.employee)

    def test_missing_and_invalid_tokens_are_rejected(self):
        for authorization in (None, "Bearer invalid"):
            with self.subTest(authorization=authorization):
                with self.assertRaises(HTTPException) as error:
                    require_admin(authorization, self.database)
                self.assertEqual(error.exception.status_code, 401)

    def test_normal_role_is_rejected(self):
        self.role.role_name = "user"
        with self.assertRaises(HTTPException) as error:
            require_admin(self.authorization, self.database)
        self.assertEqual(error.exception.status_code, 403)

    def test_inactive_database_status_is_rejected(self):
        self.database.scalar.return_value = None
        with self.assertRaises(HTTPException) as error:
            require_admin(self.authorization, self.database)
        self.assertEqual(error.exception.status_code, 401)

    def test_actor_accepts_signed_token(self):
        request = Request({
            "type": "http",
            "headers": [(b"authorization", self.authorization.encode())],
        })
        self.assertEqual(extract_actor_employee_code(request), "ADM001")
