from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authorization.policy_scope_evaluator import Assignment, Authority, Decision, Identity, Policy, decide
from app.models.action_registry import ActionRegistryRecord
from app.models.action_log import ActionLogRecord
from app.models.authority import AuthorityRecord
from app.models.policy import PolicyRecord
from app.models.policy_assignment import PolicyAssignmentRecord
from app.models.employees import Employees


@dataclass(frozen=True)
class ActionDecision:
    result: str
    reason: str
    action_code: str
    assignment_id: str | None = None
    policy_id: int | None = None
    authority_id: str | None = None


def _identity(employee: Employees) -> Identity:
    return Identity(
        employee_code=employee.employee_code,
        role_id=employee.role_id,
        position_id=employee.position_id,
        field_id=employee.field_id,
        department_id=employee.department_id,
        division_id=employee.division_id,
        route_id=employee.routes_id,
        active=employee.is_active is True or employee.is_active == 1,
    )


def decide_attendance_action(
    db: Session,
    actor: Employees,
    action_code: str,
    work_date: date,
) -> ActionDecision:
    if action_code not in {"attendance.checkin", "attendance.checkout"}:
        return ActionDecision("DENY", "Unsupported attendance action", action_code)

    action = db.scalar(select(ActionRegistryRecord).where(ActionRegistryRecord.action_code == action_code))
    if not action or not action.is_active:
        return ActionDecision("DENY", "Action is not active", action_code)
    try:
        definition = json.loads(action.action_json)
    except (TypeError, ValueError):
        return ActionDecision("DENY", "Invalid action definition", action_code)
    operation = action_code.split(".", 1)[1]
    if (
        not isinstance(definition, dict)
        or set(definition) - {"resource", "operation", "scope_check", "audit_required"}
        or definition.get("resource") != "attendance"
        or definition.get("operation") != operation
    ):
        return ActionDecision("DENY", "Action definition does not match operation", action_code)
    if action.default_approval not in {"NONE", "BY_POLICY", "REQUIRED"}:
        return ActionDecision("DENY", "Unknown approval rule", action_code)

    assignments: list[Assignment] = []
    authorities: dict[str, Authority] = {}
    policies: dict[str, Policy] = {}
    policy_ids: dict[str, int] = {}
    authority_ids: dict[str, str] = {}
    rows = db.execute(
        select(
            PolicyAssignmentRecord.assignment_id, PolicyAssignmentRecord.auth_id,
            PolicyAssignmentRecord.policy_id, PolicyAssignmentRecord.subject_type,
            PolicyAssignmentRecord.subject_id, PolicyAssignmentRecord.overrides_json,
            PolicyAssignmentRecord.effective_from, PolicyAssignmentRecord.effective_to,
            PolicyAssignmentRecord.status.label("assignment_status"),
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
        .order_by(PolicyAssignmentRecord.priority.desc(), PolicyAssignmentRecord.assignment_id)
    ).mappings()
    for row in rows:
        try:
            rules = json.loads(row["rules_json"])
            protected = json.loads(row["protected_rules_json"])
            overrides = json.loads(row["overrides_json"])
            scope = json.loads(row["scope_json"])
            if not all(isinstance(value, dict) for value in (rules, protected, overrides, scope)):
                continue
            if row["parent_policy_id"] is not None or set(rules) - {"grants", "conditions", "obligations"}:
                continue
            grants = rules.get("grants")
            if (
                not isinstance(grants, list)
                or not grants
                or any(
                    not isinstance(grant, dict)
                    or set(grant) != {"resource", "actions"}
                    or not isinstance(grant["actions"], list)
                    or any(not isinstance(value, str) for value in grant["actions"])
                    for grant in grants
                )
            ):
                continue
            conditions = rules.get("conditions", {})
            if not isinstance(conditions, dict) or set(conditions) - {"require_active_employment"}:
                continue
            obligations = rules.get("obligations", {})
            if not isinstance(obligations, dict) or set(obligations) - {"approval"}:
                continue
            if protected:
                continue
            assignment = Assignment(
                assignment_id=row["assignment_id"],
                policy_id=str(row["policy_id"]),
                auth_id=row["auth_id"],
                subject_type=row["subject_type"],
                subject_id=row["subject_id"],
                status=row["assignment_status"],
                effective_from=row["effective_from"],
                effective_to=row["effective_to"],
                overrides_json=overrides,
            )
        except (TypeError, ValueError, KeyError):
            continue
        assignments.append(assignment)
        authorities[row["auth_id"]] = Authority(row["auth_id"], row["auth_scope"], scope, True)
        policies[str(row["policy_id"])] = Policy(str(row["policy_id"]), rules, protected, "ACTIVE")
        policy_ids[assignment.assignment_id] = row["policy_id"]
        authority_ids[assignment.assignment_id] = row["auth_id"]

    decision: Decision = decide(
        actor=_identity(actor), target=_identity(actor), resource="attendance",
        operation=operation, day=work_date, assignments=assignments,
        authorities=authorities, policies=policies,
    )
    result = decision.result
    if result == "ALLOW" and action.default_approval == "REQUIRED":
        result = "REQUIRE_APPROVAL"
    return ActionDecision(
        result=result,
        reason=decision.reason,
        action_code=action_code,
        assignment_id=decision.assignment_id,
        policy_id=policy_ids.get(decision.assignment_id),
        authority_id=authority_ids.get(decision.assignment_id),
    )


def record_attendance_action(
    db: Session,
    decision: ActionDecision,
    actor_code: str,
    work_date: date,
    resource_id: str,
) -> None:
    actor = db.get(Employees, actor_code)
    actor_name = f"{actor.first_name} {actor.last_name}".strip() if actor else None
    policy = db.get(PolicyRecord, decision.policy_id) if decision.policy_id is not None else None
    authority = db.get(AuthorityRecord, decision.authority_id) if decision.authority_id is not None else None
    details = {
        "reason": decision.reason,
        "actor_name_at_event": actor_name,
        "target_name_at_event": actor_name,
        "policy_code_at_event": policy.policy_code if policy else None,
        "policy_name_at_event": policy.policy_name if policy else None,
        "policy_version_at_event": policy.version if policy else None,
        "authority_name_at_event": authority.auth_name if authority else None,
    }
    db.add(ActionLogRecord(
        event_id=str(uuid4()),
        action_instance_id=f"attendance:{actor_code}:{work_date.isoformat()}",
        policy_id=decision.policy_id,
        policy_assignment_id=decision.assignment_id,
        authority_id=decision.authority_id,
        action_code=decision.action_code,
        event_type="EXECUTED" if decision.result == "ALLOW" else "DECISION",
        actor_employee_code=actor_code,
        resource_type="ATTENDANCE",
        resource_id=resource_id,
        target_employee_code=actor_code,
        decision=decision.result,
        details_json=json.dumps(details),
        idempotency_key=str(uuid4()),
    ))
