import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from app.core.db.error_handler import DatabaseErrorMiddleware


@pytest.mark.parametrize("errno", [1205, 1213])
def test_transaction_conflict_returns_retryable_response(errno):
    app = FastAPI()
    app.add_middleware(DatabaseErrorMiddleware)

    @app.post("/conflict")
    def conflict():
        raise OperationalError("UPDATE records", {}, Exception(errno, "simulated conflict"))

    @app.get("/health")
    def health():
        return {"status": "ok"}

    with TestClient(app) as client:
        response = client.post("/conflict")
        assert response.status_code == 503
        assert response.json()["detail"]["error"] == "DB_TRANSACTION_BUSY"
        assert client.get("/health").json() == {"status": "ok"}
