"""Exercise the real FastAPI decorators with synthetic identities, without a live database."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.dependencies.admin import admin_required
from app.api.dependencies.employee import employee_required
from app.api.dependencies.hr import hr_required
from app.api.dependencies.team import team_required
from app.core.db.engine import get_db
from app.models.roles import Role
from app.models.fields import Field
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.positions import Position


@pytest.fixture
def api():
    app = FastAPI()
    calls = []

    @app.get("/employee")
    @employee_required
    def employee(actor):
        calls.append("employee")
        return {"employee_code": actor.employee_code}

    @app.get("/hr")
    @hr_required
    def hr():
        calls.append("hr")
        return {"ok": True}

    @app.get("/team")
    @team_required
    def team():
        calls.append("team")
        return {"ok": True}

    @app.get("/admin")
    @admin_required
    def admin():
        calls.append("admin")
        return {"ok": True}

    db = MagicMock()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        yield app, client, db, calls


@pytest.mark.parametrize("path", ["/employee", "/hr", "/team", "/admin"])
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
def test_missing_or_invalid_session_is_rejected(api, path, headers):
    _, client, _, calls = api
    assert client.get(path, headers=headers).status_code == 401
    assert calls == []


@pytest.mark.parametrize(
    "role,hr_member,team_member,expected",
    [
        ("Employee", False, False, {"employee"}),
        ("Employee", True, False, {"employee", "hr"}),
        ("Employee", False, True, {"employee", "team"}),
        ("Employee", True, True, {"employee", "hr", "team"}),
        ("Admin", False, False, {"employee", "admin"}),
        ("Super_Admin", False, False, {"employee", "admin"}),
    ],
)
def test_role_guards_are_independent(api, role, hr_member, team_member, expected, monkeypatch):
    app, client, db, calls = api
    field_id = 2
    department_id = 12 if hr_member else 3
    division_id = 21 if hr_member else 4
    actor = SimpleNamespace(
        employee_code="TEST01", is_active=True, role_id=1, position_id=7,
        field_id=field_id, department_id=department_id, division_id=division_id,
        first_name='Test', last_name='Employee', email='test@example.invalid',
    )
    for guard_module in ('employee', 'hr', 'team', 'admin'):
        monkeypatch.setattr(f'app.api.dependencies.{guard_module}.extract_actor_employee_code', lambda request: actor.employee_code)
    db.query.return_value.filter.return_value.first.return_value = actor
    db.scalar.return_value = actor.employee_code
    rows = {
        (Role, 1): SimpleNamespace(role_name=role),
        (Position, 7): SimpleNamespace(is_active=True),
        (Field, field_id): SimpleNamespace(is_active=True),
        (Department, department_id): SimpleNamespace(
            is_active=True, department_id=department_id, field_id=field_id,
            department_name="ฝ่ายบริหารงานทั่วไป" if hr_member else "Operations",
        ),
        (Divisions, division_id): SimpleNamespace(
            is_active=True, department_id=department_id, field_id=field_id,
            division_name="ส่วนบริหารงานบุคคล" if hr_member else "Operations",
        ),
    }
    db.get.side_effect = lambda model, key: rows.get((model, key))
    db.scalars.return_value.all.return_value = ["DISTRICT_MANAGER"] if team_member else []
    for name in ("employee", "hr", "team", "admin"):
        # A query parameter cannot grant a permission.
        response = client.get("/" + name, params={"management_mode": name})
        assert response.status_code == (200 if name in expected else 403)
        if name == "employee":
            assert response.json() == {"employee_code": "TEST01"}
    assert set(calls) == expected
    assert len(calls) == len(expected)
