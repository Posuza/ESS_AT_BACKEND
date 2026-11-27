"""HR management catalogue and guarded lifecycle operations.

Policy/authority/action assignments are READ-ONLY. Do not use this API to
self-grant permissions or to activate global action switches.
"""
from __future__ import annotations
import json
from datetime import date, datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, func, or_, and_, true
from sqlalchemy.orm import Session
from app.api.dependencies import get_current_employee
from app.core import get_db
from app.models.employees import Employees
from app.models.roles import Role
from app.models.action_registry import ActionRegistryRecord
from app.models.authority import AuthorityRecord
from app.models.policy import PolicyRecord
from app.models.policy_assignment import PolicyAssignmentRecord
from app.models.attendance_schedule import AttendanceSchedule, AttendanceScheduleAssignment
from app.models.audit_logs import AuditLog
from app.models.action_log import ActionLogRecord
from app.api.endpoints.management_overview import _active_context
from app.authorization.runtime import _identity
from app.authorization.evaluator import decide

router = APIRouter(prefix="/governance", tags=["hr_governance"])

def _actor(db: Session = Depends(get_db), employee: Employees = Depends(get_current_employee)) -> Employees:
    role = db.get(Role, employee.role_id)
    if not role or role.role_name.strip().lower() not in {"hr", "admin", "super admin"}:
        raise HTTPException(403, "HR/Admin required")
    if not employee.is_active:
        raise HTTPException(403, "Inactive account")
    return employee

def _check(db: Session, actor: Employees, code: str, resource: str, operation: str) -> None:
    action = db.scalar(select(ActionRegistryRecord).where(ActionRegistryRecord.action_code == code))
    if action is None or not action.is_active:
        raise HTTPException(403, f"Action {code} is inactive; administrator approval required")
    try:
        definition = json.loads(action.action_json)
    except (TypeError, ValueError):
        raise HTTPException(403, "Invalid action registry definition")
    if not isinstance(definition, dict) or definition.get("resource") != resource or definition.get("operation") != operation:
        raise HTTPException(403, "Action registry mismatch")
    assignments, authorities, policies = _active_context(db)
    verdict = decide(actor=_identity(actor), target=_identity(actor), resource=resource, operation=operation,
                     day=date.today(), assignments=assignments, authorities=authorities, policies=policies)
    if verdict.result != "ALLOW":
        raise HTTPException(403, f"Action not approved: {verdict.reason}")
    # The catalogue and global schedule mutations expose organization-wide data.
    # A department-only policy cannot authorize them, even for the HR role.
    matched = next((a for a in assignments if a.assignment_id == verdict.assignment_id), None)
    authority = authorities.get(matched.auth_id) if matched else None
    if authority is None or authority.auth_scope != "ORGANIZATION" or authority.scope_json != {"all": True}:
        raise HTTPException(403, "Active organization-wide grant is required")

def _audit(db: Session, actor: Employees, request: Request, action: str, resource_id: str, before: dict, after: dict, reason: str) -> None:
    db.add(AuditLog(employee_code=actor.employee_code, user_name=actor.employee_code,
                    ip_address=request.client.host if request.client else "unknown",
                    action=json.dumps({"type": action, "resource_id": resource_id, "before": before,
                                       "after": after, "reason": reason}, ensure_ascii=False, default=str)))

@router.get("/catalogue")
def catalogue(db: Session = Depends(get_db), actor: Employees = Depends(_actor)) -> dict:
    _check(db, actor, "policy.read", "policy", "read")
    actions = list(db.scalars(select(ActionRegistryRecord).order_by(ActionRegistryRecord.action_code)))
    authorities = list(db.scalars(select(AuthorityRecord).order_by(AuthorityRecord.auth_id)))
    policies = list(db.scalars(select(PolicyRecord).order_by(PolicyRecord.policy_code, PolicyRecord.version.desc())))
    grants = list(db.scalars(select(PolicyAssignmentRecord).order_by(PolicyAssignmentRecord.assignment_id)))
    return {
        "actions": [{"code": a.action_code, "resource": a.resource_type, "active": bool(a.is_active),
                     "sensitivity": a.sensitivity, "approval": a.default_approval} for a in actions],
        "authorities": [{"id": a.auth_id, "name": a.auth_name, "scope": a.auth_scope,
                         "active": bool(a.active)} for a in authorities],
        "policies": [{"id": p.policy_id, "code": p.policy_code, "name": p.policy_name,
                      "category": p.policy_category, "status": p.status, "version": p.version, "created_by": p.created_by} for p in policies],
        "assignments": [{"id": a.assignment_id, "auth_id": a.auth_id, "policy_id": a.policy_id,
                         "subject_type": a.subject_type, "subject_id": a.subject_id,
                         "status": a.status, "from": str(a.effective_from), "to": str(a.effective_to) if a.effective_to else None,
                         "approved": bool(a.approved_by), "assigned_by": a.assigned_by, "approved_by": a.approved_by} for a in grants],
    }

class ScheduleChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_active: bool | None = None
    reason: str = Field(min_length=8, max_length=500)

def change_schedule(schedule_id: int, payload: ScheduleChange, request: Request,
                    db: Session = Depends(get_db), actor: Employees = Depends(_actor)) -> dict:
    _check(db, actor, "attendance.schedule_manage", "attendance", "schedule_manage")
    schedule = db.get(AttendanceSchedule, schedule_id)
    if schedule is None:
        raise HTTPException(404, "Schedule not found")
    if schedule.operational: raise HTTPException(409, "Use the operational schedule editor")
    before = {"name": schedule.schedule_name, "is_active": bool(schedule.is_active)}
    if payload.name is None and payload.is_active is None:
        raise HTTPException(400, "No changes")
    if payload.is_active is False and db.scalar(select(AttendanceScheduleAssignment.schedule_assign_id).where(
        AttendanceScheduleAssignment.schedule_id == schedule_id,
        AttendanceScheduleAssignment.is_active.is_(True),
        AttendanceScheduleAssignment.effective_from <= date.today(),
        (AttendanceScheduleAssignment.effective_to.is_(None) | (AttendanceScheduleAssignment.effective_to >= date.today()))
    )) is not None:
        raise HTTPException(409, "Active assignments reference this schedule; end them first")
    if payload.name is not None:
        schedule.schedule_name = payload.name.strip()
    if payload.is_active is not None:
        schedule.is_active = payload.is_active
    schedule.updated_by = actor.employee_code
    schedule.updated_at = datetime.now()
    after = {"name": schedule.schedule_name, "is_active": bool(schedule.is_active)}
    _audit(db, actor, request, "HR_SCHEDULE_CHANGED", str(schedule_id), before, after, payload.reason.strip())
    db.commit()
    return {"ok": True, "id": schedule_id}

class AssignmentEnd(BaseModel):
    effective_to: date
    reason: str = Field(min_length=8, max_length=500)

def end_assignment(assignment_id: int, payload: AssignmentEnd, request: Request,
                   db: Session = Depends(get_db), actor: Employees = Depends(_actor)) -> dict:
    _check(db, actor, "attendance.schedule_manage", "attendance", "schedule_manage")
    assignment = db.get(AttendanceScheduleAssignment, assignment_id)
    if assignment is None:
        raise HTTPException(404, "Assignment not found")
    if db.get(AttendanceSchedule, assignment.schedule_id).operational: raise HTTPException(409, "Use the operational schedule editor")
    if not assignment.is_active or payload.effective_to < assignment.effective_from:
        raise HTTPException(409, "Invalid assignment state or end date")
    if assignment.effective_to and payload.effective_to > assignment.effective_to:
        raise HTTPException(409, "Cannot extend assignment by ending it")
    before = {"effective_to": str(assignment.effective_to) if assignment.effective_to else None}
    assignment.effective_to = payload.effective_to
    assignment.updated_by = actor.employee_code
    assignment.updated_at = datetime.now()
    _audit(db, actor, request, "HR_ASSIGNMENT_ENDED", str(assignment_id), before,
           {"effective_to": str(assignment.effective_to)}, payload.reason.strip())
    db.commit()
    return {"ok": True, "id": assignment_id}


# Read-only log of action decisions and approval events. Uses the same explicit,
# organization-wide governance permission as the catalogue; never a role-only gate.
@router.get("/action-logs")
def governance_action_logs(
    page: int = Query(default=1, ge=1, le=1000000),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str = Query(default="", max_length=120),
    decision: str = Query(default="", max_length=32),
    event_type: str = Query(default="", max_length=40),
    from_date: date | None = None,
    to_date: date | None = None,
    db: Session = Depends(get_db),
    actor: Employees = Depends(_actor),
) -> dict:
    # No unauthenticated access and no department-scoped widening.
    _check(db, actor, "policy.read", "policy", "read")
    if from_date and to_date and from_date > to_date:
        raise HTTPException(422, "from_date must not exceed to_date")
    conditions = []
    term = search.strip()
    if term:
        pattern = f"%{term}%"
        conditions.append(or_(
            ActionLogRecord.action_code.ilike(pattern),
            ActionLogRecord.event_type.ilike(pattern),
            ActionLogRecord.actor_employee_code.ilike(pattern),
            ActionLogRecord.resource_type.ilike(pattern),
            ActionLogRecord.resource_id.ilike(pattern),
            ActionLogRecord.action_instance_id.ilike(pattern),
        ))
    if decision:
        conditions.append(ActionLogRecord.decision == decision.upper())
    if event_type:
        conditions.append(ActionLogRecord.event_type == event_type)
    if from_date:
        conditions.append(ActionLogRecord.occurred_at >= from_date.isoformat())
    if to_date:
        conditions.append(ActionLogRecord.occurred_at < (to_date + timedelta(days=1)).isoformat())
    predicate = and_(*conditions) if conditions else true()
    total = db.scalar(select(func.count()).select_from(ActionLogRecord).where(predicate)) or 0
    entries = db.scalars(select(ActionLogRecord).where(predicate)
        .order_by(ActionLogRecord.occurred_at.desc(), ActionLogRecord.event_id.desc())
        .offset((page - 1) * page_size).limit(page_size)).all()
    def present(row: ActionLogRecord) -> dict:
        try:
            detail = json.loads(row.details_json)
        except (ValueError, TypeError):
            detail = {}
        if not isinstance(detail, dict):
            detail = {}
        simulated = row.event_type.upper().startswith("SIMULATED") or detail.get("simulation_only") is True
        # Whitelist non-sensitive display details; do not expose arbitrary audit JSON.
        safe_details = {key: str(detail[key])[:300] for key in ("request_kind", "approval_route", "approver_role", "reason")
                        if detail.get(key) is not None}
        return {
            "id": row.event_id, "instance_id": row.action_instance_id,
            "action_code": row.action_code, "event_type": row.event_type,
            "decision": row.decision, "actor": row.actor_employee_code,
            "resource_type": row.resource_type, "resource_id": row.resource_id,
            "policy_id": row.policy_id, "policy_assignment_id": row.policy_assignment_id,
            "authority_id": row.authority_id, "occurred_at": row.occurred_at,
            "simulated": simulated, "details": safe_details,
        }
    return {"items": [present(row) for row in entries], "total": total,
            "page": page, "page_size": page_size,
            "permission": "organization-wide policy.read"}
