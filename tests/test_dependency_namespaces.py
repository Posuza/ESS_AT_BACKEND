"""Check namespace aliases and their composition with the real V5 decorators."""
import unittest
from types import SimpleNamespace

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from app.api import dependencies as dep
from app.api.dependencies import authen, authorize, get_db
from app.models.employees import Employees


class NamespaceTests(unittest.TestCase):
    def test_alias_identity(self):
        self.assertIs(authen.employee, dep.active_employee_required)
        self.assertIs(authen.active_employee, dep.active_employee_required)
        for name in ('admin', 'hr', 'roles', 'permissions', 'action',
                     'management_scope', 'management_actor', 'hr_scope', 'route_access'):
            with self.subTest(name=name):
                self.assertIs(getattr(authorize, name), getattr(dep, name + '_required'))
        self.assertIs(authorize.role, dep.roles_required)
        self.assertIs(authorize.permission, dep.permissions_required)

    def test_stacked_guards(self):
        app = FastAPI()
        calls = []
        actor = SimpleNamespace(employee_code='TEST01', role_id=1)
        state = {'role': 'admin', 'permissions': {'attendance.write'}}

        class FakeDB:
            def get(self, model, key):
                calls.append('role')
                return SimpleNamespace(role_name=state['role'])

            def scalars(self, statement):
                calls.append('permission')
                return iter(state['permissions'])

        def db():
            calls.append('db')
            yield FakeDB()

        def identity(request: Request, session=Depends(get_db)):
            calls.append('identity')
            if request.headers.get('Authorization') != 'Bearer test':
                raise HTTPException(401, 'test authentication denied')
            return actor

        app.dependency_overrides[get_db] = db
        app.dependency_overrides[dep.get_current_employee] = identity

        @app.get('/namespace')
        @authen.employee
        @authorize.admin
        @authorize.permissions('attendance.write')
        async def endpoint(current_employee: Employees = None, session=Depends(get_db)):
            return {'actor': current_employee.employee_code}

        with TestClient(app) as client:
            headers = {'Authorization': 'Bearer test'}
            self.assertEqual(client.get('/namespace').status_code, 401)
            calls.clear()
            response = client.get('/namespace', headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {'actor': 'TEST01'})
            self.assertEqual(calls.count('identity'), 1)
            self.assertEqual(calls.count('db'), 1)
            state['role'] = 'employee'
            self.assertEqual(client.get('/namespace', headers=headers).status_code, 403)
            state['role'] = 'admin'
            state['permissions'].clear()
            self.assertEqual(client.get('/namespace', headers=headers).status_code, 403)
            self.assertFalse(app.openapi()['paths']['/namespace']['get'].get('parameters'))
