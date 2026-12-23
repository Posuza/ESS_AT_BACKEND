from types import SimpleNamespace as Row
from unittest.mock import patch
import pytest
from fastapi import FastAPI, Depends
from fastapi.testclient import TestClient
from jose import jwt
from app.core.config import settings
from app.api.dependencies import employee, team, hr, admin
from app.models.roles import Role
from app.models.fields import Field
from app.models.departments import Department
from app.models.divisions import Divisions


@pytest.mark.parametrize("kind", ["employee", "team", "hr", "admin"])
def test_signed_identity_and_role_guards(kind):
    actor = Row(employee_code="TEST01", first_name="Test", last_name="User",
                email=None, is_active=True, role_id=1, position_id=1,
                field_id=1, department_id=12 if kind == "hr" else 2,
                division_id=21 if kind == "hr" else 3)
    class DB:
        def get(self, model, key):
            if model is Role:
                return Row(role_name="admin" if kind == "admin" else "employee")
            if model is Field:
                return Row(is_active=True)
            if model is Department:
                return Row(is_active=True, department_id=12, field_id=1,
                           department_name="ฝ่ายบริหารงานทั่วไป")
            if model is Divisions:
                return Row(is_active=True, department_id=12, field_id=1,
                           division_name="ส่วนบริหารงานบุคคล")
    app = FastAPI()
    app.dependency_overrides[employee.get_db] = lambda: DB()
    for name, guard in [("employee", employee.get_current_employee),
                        ("team", team.require_team_scope),
                        ("hr", hr.require_hr_scope), ("admin", admin.require_admin)]:
        def endpoint(current=Depends(guard)):
            return {"employee_code": current.employee_code}
        app.get("/" + name)(endpoint)
    token = jwt.encode({"sub": actor.employee_code}, settings.JWT_SECRET_KEY,
                       algorithm=settings.JWT_ALGORITHM)
    with patch.object(employee, "_get_active_employee", return_value=actor), \
         patch.object(employee, "set_audit_context"), \
         patch.object(team, "mapped_team_scope", return_value="FIELD" if kind == "team" else None):
        with TestClient(app) as client:
            for name in ("employee", "team", "hr", "admin"):
                assert client.get("/" + name).status_code == 401
                response = client.get("/" + name, headers={"Authorization": "Bearer " + token})
                assert response.status_code == (200 if name in ("employee", kind) else 403)
                if response.status_code == 200:
                    assert response.json()["employee_code"] == actor.employee_code
            assert client.get("/employee", headers={"Authorization": "Bearer invalid"}).status_code == 401
