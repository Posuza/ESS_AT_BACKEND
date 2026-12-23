from fastapi.testclient import TestClient
from app.main import app


def test_frontend_attendance_contract():
    paths = app.openapi()["paths"]
    expected = {
        "/api/attendance/sessions": ["get"],
        "/api/attendance/context": ["get"],
        "/api/attendance/readiness": ["get", "post"],
        "/api/attendance/management/summary": ["get"],
        "/api/attendance/personal/records": ["get"],
        "/api/attendance/management/records": ["get"],
        "/api/time-records/": ["get", "post"],
        "/api/site-locations/": ["get", "post"],
    }
    for path, methods in expected.items():
        assert path in paths, path
        for method in methods:
            assert method in paths[path], (path, method)


def test_protected_frontend_routes_reject_anonymous():
    with TestClient(app) as client:
        for path in (
            "/api/attendance/sessions",
            "/api/attendance/context",
            "/api/attendance/management/summary",
            "/api/attendance/management/records",
        ):
            response = client.get(path)
            assert response.status_code in (401, 403), (path, response.status_code)
