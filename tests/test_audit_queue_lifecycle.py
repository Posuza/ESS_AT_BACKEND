import importlib
from unittest.mock import patch
from fastapi.testclient import TestClient

logger = importlib.import_module("app.core.audit_logger")


def test_background_queue_drains():
    assert logger.drain_audit_queue()
    with patch.object(logger._service, "create") as write:
        for i in range(20):
            logger.enqueue_audit(i)
        assert logger.drain_audit_queue()
        assert [call.args[0] for call in write.call_args_list] == list(range(20))


def test_runtime_health_and_schema():
    from app.main import app
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        response = client.get("/openapi.json")
        assert response.status_code == 200
        assert "/api/health" in response.json()["paths"]
