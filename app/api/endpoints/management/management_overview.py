from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authorization.policy_scope_evaluator import Assignment, Authority, Identity, Policy, decide
from app.authorization.attendance_action_authorization import _identity
from app.core import get_db
from app.core.security.request_actor import extract_actor_employee_code
from app.models.action_registry import ActionRegistryRecord
from app.models.authority import AuthorityRecord
from app.models.policy import PolicyRecord
from app.models.policy_assignment import PolicyAssignmentRecord
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.employees import Employees

router = APIRouter(prefix="/management", tags=["management"])


def _active_context(db: Session) -> tuple[list[Assignment], dict[str, Authority], dict[str, Policy]]:
    assignments: list[Assignment] = []
    authorities: dict[str, Authority] = {}
    policies: dict[str, Policy] = {}
    rows = db.execute(
        select(
            PolicyAssignmentRecord.assignment_id, PolicyAssignmentRecord.auth_id,
            PolicyAssignmentRecord.policy_id, PolicyAssignmentRecord.subject_type,
            PolicyAssignmentRecord.subject_id, PolicyAssignmentRecord.overrides_json,
            PolicyAssignmentRecord.effective_from, PolicyAssignmentRecord.effective_to,
            AuthorityRecord.auth_scope, AuthorityRecord.scope_json,
            PolicyRecord.rules_json, PolicyRecord.protected_rules_json,
            PolicyRecord.parent_policy_id,
        )
        .join(AuthorityRecord, AuthorityRecord.auth_id == PolicyAssignmentRecord.auth_id)
        .join(PolicyRecord, PolicyRecord.policy_id == PolicyAssignmentRecord.policy_id)
        .where(
            PolicyAssignmentRecord.status == "ACTIVE",
            AuthorityRecord.active.is_(True),
            PolicyRecord.status == "ACTIVE",
        )
    ).mappings()
    for row in rows:
        try:
            scope = json.loads(row["scope_json"])
            rules = json.loads(row["rules_json"])
            protected = json.loads(row["protected_rules_json"])
            overrides = json.loads(row["overrides_json"])
            if not all(isinstance(value, dict) for value in (scope, rules, protected, overrides)):
                continue
            if row["parent_policy_id"] is not None or protected or set(rules) - {"grants", "conditions", "obligations"}:
                continue
            grants = rules.get("grants")
            if not isinstance(grants, list) or not grants or any(
                not isinstance(grant, dict)
                or set(grant) != {"resource", "actions"}
                or not isinstance(grant["actions"], list)
                or any(not isinstance(action, str) for action in grant["actions"])
                for grant in grants
            ):
                continue
            conditions = rules.get("conditions", {})
            obligations = rules.get("obligations", {})
            if not isinstance(conditions, dict) or set(conditions) - {"require_active_employment"}:
                continue
            if not isinstance(obligations, dict) or set(obligations) - {"approval"}:
                continue
            assignment = Assignment(
                assignment_id=row["assignment_id"], policy_id=str(row["policy_id"]),
                auth_id=row["auth_id"], subject_type=row["subject_type"],
                subject_id=row["subject_id"], effective_from=row["effective_from"],
                effective_to=row["effective_to"],
                overrides_json=overrides,
            )
        except (TypeError, ValueError, KeyError):
            continue
        assignments.append(assignment)
        authorities[assignment.auth_id] = Authority(assignment.auth_id, row["auth_scope"], scope)
        policies[assignment.policy_id] = Policy(assignment.policy_id, rules)
    return assignments, authorities, policies


@router.get("/overview")
def get_management_overview(request: Request, db: Session = Depends(get_db)) -> dict:
    actor_code = extract_actor_employee_code(request)
    actor = db.get(Employees, actor_code)
    if actor is None or actor.is_active not in (True, 1):
        raise HTTPException(status_code=401, detail="Inactive or missing account")

    assignments, authorities, policies = _active_context(db)
    active_actions = set()
    for row in db.execute(select(ActionRegistryRecord.action_code, ActionRegistryRecord.action_json).where(
        ActionRegistryRecord.is_active.is_(True),
        ActionRegistryRecord.action_code.in_(("employee.read", "policy.read")),
    )):
        try:
            definition = json.loads(row.action_json)
        except (TypeError, ValueError):
            continue
        if isinstance(definition, dict) and definition.get("resource") == row.action_code.split(".")[0] and definition.get("operation") == "read":
            active_actions.add(row.action_code)
    today = datetime.now(ZoneInfo("Asia/Bangkok")).date()
    actor_identity = _identity(actor)

    def allowed(target: Identity, resource: str) -> bool:
        if f"{resource}.read" not in active_actions:
            return False
        return decide(
            actor=actor_identity, target=target, resource=resource, operation="read",
            day=today, assignments=assignments, authorities=authorities, policies=policies,
        ).result == "ALLOW"

    employee_rows = db.execute(
        select(
            Employees.employee_code, Employees.first_name, Employees.last_name,
            Employees.role_id, Employees.position_id, Employees.field_id,
            Employees.department_id, Employees.division_id, Employees.routes_id,
            Department.department_name, Divisions.division_name,
        )
        .outerjoin(Department, Department.department_id == Employees.department_id)
        .outerjoin(Divisions, Divisions.division_id == Employees.division_id)
        .where(Employees.is_active.is_(True))
        .order_by(Employees.employee_code)
    ).mappings()
    employees = []
    for row in employee_rows:
        target = Identity(
            employee_code=row["employee_code"], role_id=row["role_id"],
            position_id=row["position_id"], field_id=row["field_id"],
            department_id=row["department_id"], division_id=row["division_id"],
            route_id=row["routes_id"], active=True,
        )
        if allowed(target, "employee"):
            employees.append({
                "employee_code": row["employee_code"], "first_name": row["first_name"],
                "last_name": row["last_name"], "department_id": row["department_id"],
                "division_id": row["division_id"],
                "department_name": row["department_name"], "division_name": row["division_name"],
            })

    policy_decision = decide(
        actor=actor_identity, target=actor_identity, resource="policy", operation="read",
        day=today, assignments=assignments, authorities=authorities, policies=policies,
    ) if "policy.read" in active_actions else None
    approved_assignment = next(
        (assignment for assignment in assignments if assignment.assignment_id == policy_decision.assignment_id),
        None,
    ) if policy_decision else None
    policy_authority = authorities.get(approved_assignment.auth_id) if approved_assignment else None
    can_read_policies = bool(
        policy_decision and policy_decision.result == "ALLOW"
        and policy_authority and policy_authority.auth_scope == "ORGANIZATION"
        and policy_authority.scope_json == {"all": True}
    )
    visible_policies = []
    if can_read_policies:
        visible_policies = [dict(row) for row in db.execute(
            select(
                PolicyRecord.policy_code, PolicyRecord.policy_name,
                PolicyRecord.policy_category, PolicyRecord.status,
            )
            .where(PolicyRecord.status == "ACTIVE")
            .order_by(PolicyRecord.policy_code)
        ).mappings()]
    if not employees and not can_read_policies:
        raise HTTPException(status_code=403, detail="No active management read grant")
    return {
        "actor": actor_code, "capabilities": {"employee_read": bool(employees), "policy_read": can_read_policies},
        "employees": employees, "policies": visible_policies,
    }
