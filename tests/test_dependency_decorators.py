"""Regression tests for native FastAPI guard composition (no production DB writes).

Run from backend: python -m unittest discover -s tests -p 'test_dependency_decorators.py'
Requires the application dependencies and the HTTP client package requested by Starlette (httpx or httpx2). Authorization dependencies are
explicitly overridden in this small test app; no real user credentials are used.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.api.dependencies import (
    action_required,
    active_employee_required,
    admin_required,
    guard_required,
    permissions_required,
    roles_required,
)
from app.api.dependencies.authentication.employee import get_current_employee
from app.api.dependencies.decorators.injection import inject_dependency
from app.core import get_db
from app.core.db.engine import get_db as guard_db
from app.models.employees import Employees


class DecoratorTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.role = 'admin'
        self.permissions = {'attendance.write'}
        self.action_active = False
        self.app = FastAPI()
        owner = self

        class FakeDB:
            def get(self, model, key):
                owner.calls.append('role')
                return SimpleNamespace(role_name=owner.role)

            def scalars(self, statement):
                owner.calls.append('permission')
                return iter(owner.permissions)

            def scalar(self, statement):
                owner.calls.append('action')
                return None  # A missing action must deny, even for administrators.

        def db():
            owner.calls.append('db')
            yield FakeDB()

        def identity(request: Request, session=Depends(get_db)):
            owner.calls.append('identity')
            if request.headers.get('Authorization') != 'Bearer test':
                raise HTTPException(401, 'Test authentication denied')
            return SimpleNamespace(employee_code='TEST01', role_id=1)

        self.app.dependency_overrides[get_db] = db
        self.app.dependency_overrides[get_current_employee] = identity

        @self.app.get('/sync')
        @active_employee_required
        @admin_required
        @permissions_required('attendance.write')
        def sync(actor: Employees = None, session=Depends(get_db)):
            return {'actor': actor.employee_code}

        @self.app.get('/async')
        @active_employee_required
        @roles_required(['admin'], parameter='current_employee')
        @permissions_required('attendance.write', parameter='current_employee')
        async def async_route(current_employee: Employees = None):
            return {'actor': current_employee.employee_code}

        @self.app.get('/action')
        @active_employee_required
        @admin_required
        @action_required('test.action', 'attendance', 'write')
        def action(actor: Employees = None):
            return {'actor': actor.employee_code}

        @self.app.get('/hidden')
        @active_employee_required
        @admin_required
        def hidden():
            return {'ok': True}

        @self.app.get('/first')
        @self.app.get('/second')
        @active_employee_required
        def two_routes(actor: Employees, value: str):
            return {'actor': actor.employee_code, 'value': value}

        self.client = TestClient(self.app)
        self.auth = {'Authorization': 'Bearer test'}

    def test_session_identity_is_shared(self):
        self.assertIs(get_db, guard_db)
        response = self.client.get('/sync', headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.calls.count('db'), 1)
        self.assertEqual(self.calls.count('identity'), 1)
        self.assertEqual(self.calls.count('role'), 1)
        self.assertEqual(self.calls.count('permission'), 1)

    def test_sync_and_async(self):
        for path in ['/sync', '/async']:
            response = self.client.get(path, headers=self.auth)
            self.assertEqual(response.json(), {'actor': 'TEST01'})

    def test_missing_auth_denied(self):
        for path in ['/sync', '/async', '/action', '/hidden']:
            self.assertEqual(self.client.get(path).status_code, 401)

    def test_role_denied(self):
        self.role = 'employee'
        for path in ['/sync', '/async', '/hidden']:
            self.assertEqual(self.client.get(path, headers=self.auth).status_code, 403)

    def test_permission_denied(self):
        self.permissions.clear()
        for path in ['/sync', '/async']:
            self.assertEqual(self.client.get(path, headers=self.auth).status_code, 403)

    def test_action_denied_even_for_admin(self):
        response = self.client.get('/action', headers=self.auth)
        self.assertEqual(response.status_code, 403)
        self.assertIn('action', self.calls)

    def test_two_routes_and_required_parameter(self):
        for path in ['/first', '/second']:
            self.assertEqual(self.client.get(path, params={'value': 'x'}).status_code, 401)
            response = self.client.get(path, params={'value': 'x'}, headers=self.auth)
            self.assertEqual(response.json(), {'actor': 'TEST01', 'value': 'x'})

    def test_openapi_hides_injected_parameters(self):
        for methods in self.app.openapi()['paths'].values():
            for operation in methods.values():
                for param in operation.get('parameters', []):
                    self.assertNotIn(param['name'], {'actor', 'current_employee'})
                    self.assertFalse(param['name'].startswith('_ess_guard'))


if __name__ == '__main__':
    unittest.main()
