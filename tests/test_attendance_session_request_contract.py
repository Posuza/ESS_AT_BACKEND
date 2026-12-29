"""The API must accept the same GS session code the master calendar issues."""
from datetime import date
from hashlib import sha256
from inspect import signature
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.endpoints import attendance_readiness as readiness
from app.core.attendance_session_code import make_group_session_code
from app.schemas.time_record import TimeRecordCheckIn, TimeRecordCheckOut
from app.services.scheduling import attendance_schedule, code_lookup

DAY = date(2027, 1, 4)
EMPLOYEE = "622057"
ALIASES = ("emp_shift_code", "day_item_code", "schedule_session_id")


@pytest.fixture
def session_code():
    plan = attendance_schedule.group_plans(
        dict(employee_code=EMPLOYEE, work_date=DAY.isoformat(),
             assignment_code="EGA1", calendar_item_code="CI1",
             employee_group_code="G1", group_shift_code="S-FULL-V1",
             shift_name="Office", day_type="WORK", duration_type=24,
             work_periods=[{"start_at": "2027-01-04T08:00:00", "end_at": "2027-01-04T17:00:00"}],
             overtime_periods=[], ot_type="NONE", flexible_ot_start_at=None),
        EMPLOYEE, DAY,
    )[0]
    expected = "GS" + sha256(json.dumps(
        [EMPLOYEE, DAY.isoformat(), "EGA1", "CI1"], separators=(",", ":")
    ).encode()).hexdigest()[:48]
    assert plan.schedule_session_id == expected
    assert plan.snapshot["emp_shift_code"] == expected
    return expected


def checkin_payload(alias, code):
    return dict(employee_code=EMPLOYEE, work_date=DAY.isoformat(), created_by=EMPLOYEE,
                checkin="08:00", current_latitude=13.75, current_longitude=100.5,
                **{alias: code})


@pytest.mark.parametrize("alias", ALIASES)
def test_generated_session_code_accepted_by_both_request_models(session_code, alias):
    payload = {"work_date": DAY.isoformat(), alias: session_code}
    assert readiness.ReadinessSubmission.model_validate(payload).schedule_session_id == session_code
    assert TimeRecordCheckIn.model_validate(checkin_payload(alias, session_code)).schedule_session_id == session_code


@pytest.mark.parametrize("bad_code", [
    "DABC20270104-1", "GS" + "a" * 47, "GS" + "a" * 49,
    "GS" + "A" * 48, "GS" + "g" * 48, "CI1", "EGA1",
])
def test_retired_or_malformed_codes_rejected(bad_code):
    with pytest.raises(ValidationError):
        readiness.ReadinessSubmission.model_validate({"emp_shift_code": bad_code})
    with pytest.raises(ValidationError):
        TimeRecordCheckIn.model_validate(checkin_payload("emp_shift_code", bad_code))


def test_checkout_still_uses_existing_record_contract():
    # Checkout targets an existing attendance record, not a new session ID.
    payload = TimeRecordCheckOut(checkout="17:00", updated_by=EMPLOYEE,
                                 current_latitude=13.75, current_longitude=100.5)
    assert payload.checkout == "17:00"


def test_readiness_post_accepts_frontend_payload(session_code, monkeypatch):
    # Actual readiness route and request validation; only authentication/DB
    # and the service write are replaced for this isolated HTTP test.
    app = FastAPI()
    app.include_router(readiness.router, prefix="/api")
    app.dependency_overrides[readiness.get_db] = lambda: object()
    actor_dependency = signature(readiness.set_my_readiness).parameters["actor"].default.dependency
    app.dependency_overrides[actor_dependency] = lambda: SimpleNamespace(employee_code=EMPLOYEE)
    calls = []

    def fake_set_readiness(db, employee_code, **kwargs):
        calls.append((employee_code, kwargs))
        return {"ready": True, "emp_shift_code": kwargs["session_id"]}

    monkeypatch.setattr(readiness, "set_readiness", fake_set_readiness)
    with TestClient(app) as client:
        response = client.post("/api/attendance/readiness", json={
            "status": "READY", "work_date": DAY.isoformat(), "emp_shift_code": session_code,
        })
        assert response.status_code == 200, response.text
        assert response.json()["emp_shift_code"] == session_code
        assert calls[0][0] == EMPLOYEE
        assert calls[0][1]["work_date"] == DAY
        invalid = client.post("/api/attendance/readiness", json={
            "status": "READY", "work_date": DAY.isoformat(), "emp_shift_code": "DABC20270104-1",
        })
        assert invalid.status_code == 422
        assert len(calls) == 1


def test_valid_format_is_not_authorization(session_code, monkeypatch):
    wrong_employee_code = make_group_session_code("000001", DAY, "EGA1", "CI1")
    def published(db, employee_code, work_date, session_id):
        return [object()] if (employee_code, work_date, session_id) == (EMPLOYEE, DAY, session_code) else []
    monkeypatch.setattr(attendance_schedule, "published_plans", published)
    assert code_lookup.resolve_day_item(None, EMPLOYEE, DAY, session_code) == session_code
    with pytest.raises(HTTPException) as denied:
        code_lookup.resolve_day_item(None, EMPLOYEE, DAY, wrong_employee_code)
    assert denied.value.status_code == 409
    with pytest.raises(HTTPException) as bad_date:
        code_lookup.resolve_day_item(None, EMPLOYEE, date(2027, 1, 5), session_code)
    assert bad_date.value.status_code == 409
