from fastapi.testclient import TestClient
from app.main import app


def test_frontend_attendance_contract():
    paths = app.openapi()["paths"]
    expected = {
        "/api/attendance/sessions": ["get"],
        "/api/attendance/context": ["get"],
        "/api/attendance/readiness": ["get", "post"],
        "/api/attendance/personal/records": ["get"],
        "/api/time-records/": ["get", "post"],
        "/api/site-locations/": ["get"],
    }
    for area in ("team", "hr", "admin"):
        for suffix in ("summary", "records", "records/{time_record_id}", "employees/{employee_code}/records"):
            expected[f"/api/attendance/{area}/{suffix}"] = ["get"]
        for suffix in ("overview", "readiness", "readiness/{employee_code}/details"):
            expected[f"/api/management/{area}/{suffix}"] = ["get"]
    for path, methods in expected.items():
        assert path in paths, path
        for method in methods:
            assert method in paths[path], (path, method)


def test_protected_frontend_routes_reject_anonymous():
    with TestClient(app) as client:
        for path in (
            "/api/attendance/sessions",
            "/api/attendance/context",
            *(f"/api/attendance/{area}/{suffix}" for area in ("team", "hr", "admin") for suffix in ("summary", "records")),
            *(f"/api/management/{area}/{suffix}" for area in ("team", "hr", "admin") for suffix in ("overview", "readiness")),
        ):
            response = client.get(path)
            assert response.status_code in (401, 403), (path, response.status_code)


def test_role_routes_bind_exact_guard_and_hide_actor():
    from fastapi.routing import APIRoute
    from app.api.dependencies.team import team_required
    from app.api.dependencies.hr import hr_required
    from app.api.dependencies.admin import admin_required
    guards = {"team": team_required, "hr": hr_required, "admin": admin_required}
    for area, guard in guards.items():
        routes = [route for route in app.routes if isinstance(route, APIRoute)
                  and route.path.startswith((f"/api/attendance/{area}/", f"/api/management/{area}/"))]
        assert len(routes) == 7, (area, [route.path for route in routes])
        for route in routes:
            assert any(getattr(dep.call, "__qualname__", "") == guard.__qualname__ + ".<locals>.validate" and dep.name == "actor" for dep in route.dependant.dependencies), route.path
            assert not any(param.name in ("actor", "team_only", "management_mode") for param in route.dependant.query_params), route.path


def test_no_duplicate_attendance_role_routes():
    from fastapi.routing import APIRoute
    seen = set()
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith(("/api/attendance/", "/api/management/")):
            continue
        for method in route.methods:
            key = (route.path, method)
            assert key not in seen, key
            seen.add(key)


def test_location_management_has_no_unscoped_routes():
    paths = app.openapi()["paths"]
    assert set(paths["/api/site-locations/"]) == {"get"}
    assert set(paths["/api/site-locations/{location_id}"]) == {"get"}
    assert not any(path.startswith("/api/hr/user-location-assignments") for path in paths)
    for area in ("team", "hr", "admin"):
        assert "post" in paths[f"/api/{area}/locations/site-locations/"]
        assert "get" in paths[f"/api/{area}/locations/hr/user-location-assignments/groups"]
