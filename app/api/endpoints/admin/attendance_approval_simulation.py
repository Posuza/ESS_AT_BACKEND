"""Read-only demo of approval routes; never changes real attendance approval."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.dependencies.authorization.admin import admin_required
from app.core import get_db, settings
from app.models.employees import Employees
from app.models.time_record import TimeRecord
from app.models.action_log import ActionLogRecord
from app.services.leave_policy_simulation import evaluate_grant, evaluate_leave


router = APIRouter(prefix="/attendance-approval-simulation", tags=["attendance_approval_simulation"])

ApprovalRoute = Literal["SUPERVISOR_ONLY", "DEPARTMENT_ONLY", "DEPARTMENT_HR", "SUPERVISOR_HR", "HR_ONLY"]
ApproverRole = Literal["SUPERVISOR", "DEPARTMENT", "HR"]
ApprovalDecision = Literal["PENDING", "APPROVED", "REJECTED"]

ROUTES: dict[str, tuple[str, ...]] = {
    "SUPERVISOR_ONLY": ("SUPERVISOR",),
    "DEPARTMENT_ONLY": ("DEPARTMENT",),
    "DEPARTMENT_HR": ("DEPARTMENT", "HR"),
    "SUPERVISOR_HR": ("SUPERVISOR", "HR"),
    "HR_ONLY": ("HR",),
}


def _demo_only() -> None:
    if settings.APP_ENV.lower() == "production":
        raise HTTPException(status_code=404, detail="Simulation is unavailable")


def simulate_approval(route: str, decisions: dict[str, str]) -> dict:
    required = ROUTES[route]
    if set(decisions) - set(required):
        raise ValueError("Decision role is not required by this route")
    state = {role: decisions.get(role, "PENDING") for role in required}
    status = (
        "REJECTED" if "REJECTED" in state.values()
        else "APPROVED" if all(value == "APPROVED" for value in state.values())
        else "PENDING"
    )
    return {
        "approval_route": route,
        "required_approvers": list(required),
        "decisions": state,
        "status": status,
        "simulated_verified": status == "APPROVED",
    }


class SimulationInput(BaseModel):
    approval_route: ApprovalRoute
    decisions: dict[ApproverRole, ApprovalDecision] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_roles(self) -> "SimulationInput":
        if set(self.decisions) - set(ROUTES[self.approval_route]):
            raise ValueError("Decision role is not required by this route")
        return self


class SimulatedRequestInput(BaseModel):
    employee_code: str
    time_record_id: str = Field(pattern=r"^tr[0-9]{6,}$")
    request_kind: Literal["WFH", "LOCATION_CHANGE", "PARTIAL_SICK"]
    approval_route: ApprovalRoute
    reason: str | None = Field(default=None, max_length=255)
    leave_start_at: str | None = Field(default=None, max_length=40)
    leave_end_at: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def valid_leave_window(self) -> "SimulatedRequestInput":
        if (self.leave_start_at is None) != (self.leave_end_at is None):
            raise ValueError("Both leave_start_at and leave_end_at are required")
        if self.leave_start_at is not None:
            if self.request_kind != "PARTIAL_SICK":
                raise ValueError("A leave window requires PARTIAL_SICK")
            try:
                start = datetime.fromisoformat(self.leave_start_at)
                end = datetime.fromisoformat(self.leave_end_at)
                if start.tzinfo != end.tzinfo or start >= end:
                    raise ValueError("Leave end must be after leave start")
            except ValueError as exc:
                raise ValueError("Invalid leave window") from exc
        return self


class SimulatedDecisionInput(BaseModel):
    approver_role: ApproverRole
    decision: Literal["APPROVED", "REJECTED"]
    remark: str | None = Field(default=None, max_length=255)


def _append_event(
    db: Session, *, request_id: str, employee_code: str, actor_code: str,
    action_code: str, event_type: str, decision: str, details: dict,
) -> str:
    event_id = str(uuid4())
    actor = db.get(Employees, actor_code)
    target = db.get(Employees, employee_code)
    actor_name = f"{actor.first_name} {actor.last_name}".strip() if actor else None
    target_name = f"{target.first_name} {target.last_name}".strip() if target else None
    event_details = {
        "simulation_only": True,
        "actor_name_at_event": actor_name,
        "target_name_at_event": target_name,
        **details,
    }
    if event_type == "SIMULATED_APPROVAL_STEP":
        event_details["approver_name_at_event"] = actor_name
    db.add(ActionLogRecord(
        event_id=event_id,
        action_instance_id="simulation:" + request_id,
        action_code=action_code,
        event_type=event_type,
        actor_employee_code=actor_code,
        resource_type="ATTENDANCE_EXCEPTION",
        resource_id=request_id,
        target_employee_code=employee_code,
        decision=decision,
        details_json=json.dumps(event_details),
        occurred_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"),
        idempotency_key=event_id,
    ))
    db.commit()
    return event_id


@router.post("/requests", status_code=201)
@admin_required(parameter="admin")
def create_simulated_request(
    payload: SimulatedRequestInput,
    db: Session = Depends(get_db),
    admin: Employees = None,
) -> dict:
    _demo_only()
    record = db.get(TimeRecord, payload.time_record_id)
    if record is None or record.employee_code != payload.employee_code:
        raise HTTPException(status_code=400, detail="Attendance record does not belong to employee")
    if record.is_void:
        raise HTTPException(status_code=409, detail="Cancelled attendance cannot be approved")
    request_id = "SIM-REQ-" + uuid4().hex[:12]
    event_id = _append_event(
        db, request_id=request_id, employee_code=payload.employee_code,
        actor_code=payload.employee_code, action_code="attendance.request_exception",
        event_type="SIMULATED_REQUEST", decision="PENDING",
        details={"request_kind": payload.request_kind, "approval_route": payload.approval_route,
                 "time_record_id": payload.time_record_id, "work_date": record.work_date.isoformat(),
                 "submitted_by": admin.employee_code,
                 "reason": payload.reason or record.checkout_remark or record.checkin_remark,
                 "leave_start_at": payload.leave_start_at, "leave_end_at": payload.leave_end_at},
    )
    return {"request_id": request_id, "event_id": event_id, "status": "PENDING", "simulation_only": True}


@router.post("/requests/{request_id}/decisions", status_code=201)
@admin_required(parameter="admin")
def record_simulated_decision(
    request_id: str,
    payload: SimulatedDecisionInput,
    db: Session = Depends(get_db),
    admin: Employees = None,
) -> dict:
    _demo_only()
    request = db.execute(text("""
        SELECT actor_employee_code,details_json FROM at_action_logs
        WHERE event_type='SIMULATED_REQUEST' AND resource_id=:request_id
        ORDER BY occurred_at DESC,event_id DESC LIMIT 1
    """), {"request_id": request_id}).mappings().first()
    if request is None:
        raise HTTPException(status_code=404, detail="Simulated request not found")
    details = json.loads(request["details_json"])
    if not details.get("simulation_only") or payload.approver_role not in ROUTES[details["approval_route"]]:
        raise HTTPException(status_code=400, detail="Approver role is not required for this request")
    record = db.get(TimeRecord, details["time_record_id"])
    if record is None or record.is_void:
        raise HTTPException(status_code=409, detail="Attendance is missing or cancelled")
    prior_steps = db.execute(text("""
        SELECT decision,details_json FROM at_action_logs
        WHERE event_type='SIMULATED_APPROVAL_STEP' AND resource_id=:request_id
        ORDER BY occurred_at,event_id
    """), {"request_id": request_id}).mappings().all()
    latest_by_role = {}
    for step in prior_steps:
        step_details = json.loads(step["details_json"])
        latest_by_role[step_details["approver_role"]] = step["decision"]
    if latest_by_role.get(payload.approver_role) in {"APPROVED", "REJECTED"}:
        raise HTTPException(status_code=409, detail="This role has already decided")
    event_id = _append_event(
        db, request_id=request_id, employee_code=request["actor_employee_code"],
        actor_code=admin.employee_code, action_code="attendance.approve_exception",
        event_type="SIMULATED_APPROVAL_STEP", decision=payload.decision,
        details={"approver_role": payload.approver_role, "approver_code": admin.employee_code,
                 "decided_at": datetime.now(timezone.utc).isoformat(),
                 "remark": payload.remark},
    )
    latest_by_role[payload.approver_role] = payload.decision
    result = simulate_approval(details["approval_route"], latest_by_role)
    return {"request_id": request_id, "event_id": event_id, **result, "simulation_only": True}


@router.post("/evaluate")
@admin_required(parameter="_admin")
def evaluate_simulation(
    payload: SimulationInput,
    _admin: Employees = None,
) -> dict:
    _demo_only()
    return simulate_approval(payload.approval_route, payload.decisions)


class PolicySimulationInput(BaseModel):
    scenario_kind: Literal['LEAVE', 'WFH', 'ATTENDANCE_EXCEPTION', 'OVERTIME', 'OVERSEAS', 'HIERARCHY'] = 'LEAVE'
    employee_code: str
    request_assignment_id: str
    evaluation_date: date
    decisions: dict[str, ApprovalDecision] = Field(default_factory=dict)


@router.post("/policy-evaluate")
@admin_required(parameter="_admin")
def evaluate_policy_simulation(
    payload: PolicySimulationInput,
    db: Session = Depends(get_db),
    _admin: Employees = None,
) -> dict:
    _demo_only()
    try:
        return evaluate_leave(db, **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ScopeSimulationInput(BaseModel):
    scenario_kind: Literal['LEAVE', 'WFH', 'ATTENDANCE_EXCEPTION', 'OVERTIME', 'OVERSEAS', 'HIERARCHY']
    reviewer_code: str
    target_employee_code: str
    assignment_id: str
    evaluation_date: date


@router.post('/scope-evaluate')
@admin_required(parameter="_admin")
def evaluate_scope_simulation(
    payload: ScopeSimulationInput,
    db: Session = Depends(get_db),
    _admin: Employees = None,
) -> dict:
    _demo_only()
    return {'simulation_only': True, **evaluate_grant(
        db, payload.assignment_id, payload.reviewer_code, payload.target_employee_code,
        'review', payload.evaluation_date, payload.scenario_kind,
    )}


@router.get("/")
@admin_required(parameter="_admin")
def list_simulated_requests(
    db: Session = Depends(get_db),
    _admin: Employees = None,
) -> list[dict]:
    _demo_only()
    rows = db.execute(text("""
        SELECT event_id,resource_id,actor_employee_code,details_json
        FROM at_action_logs WHERE event_type='SIMULATED_REQUEST'
        ORDER BY resource_id
    """)).mappings().all()
    step_rows = db.execute(text("""
        SELECT event_id,resource_id,decision,details_json,occurred_at
        FROM at_action_logs WHERE event_type='SIMULATED_APPROVAL_STEP'
        ORDER BY occurred_at,event_id
    """)).mappings().all()
    steps_by_request: dict[str, dict[str, dict]] = {}
    for step in step_rows:
        details = json.loads(step["details_json"])
        if not details.get("simulation_only"):
            continue
        steps_by_request.setdefault(step["resource_id"], {})[details["approver_role"]] = {
            "event_id": step["event_id"],
            "approver_role": details["approver_role"], "decision": step["decision"],
            "approver_code": details["approver_code"], "decided_at": details["decided_at"],
        }
    result = []
    for row in rows:
        details = json.loads(row["details_json"])
        if not details.get("simulation_only"):
            continue
        employee = db.get(Employees, row["actor_employee_code"])
        record = db.get(TimeRecord, details["time_record_id"])
        steps = list(steps_by_request.get(row["resource_id"], {}).values())
        decisions = {step["approver_role"]: step["decision"] for step in steps}
        summary = simulate_approval(details["approval_route"], decisions)
        result.append({
            "request_id": row["resource_id"], "employee_code": row["actor_employee_code"],
            "request_event_id": row["event_id"],
            "first_name": employee.first_name, "last_name": employee.last_name,
            "work_date": details["work_date"], "request_kind": details["request_kind"],
            "leave_start_at": details.get("leave_start_at"),
            "leave_end_at": details.get("leave_end_at"),
            "reason": details.get("reason"),
            "time_record_id": details["time_record_id"],
            "checkin_location_type": record.checkin_location_type,
            "checkin_location_id": record.checkin_location_id,
            "checkout_location_type": record.checkout_location_type,
            "checkout_location_id": record.checkout_location_id,
            "approval_steps": sorted(steps, key=lambda step: step["approver_role"]),
            **summary,
            "simulation_only": True,
        })
    return result
