"""Reusable policy decision algorithm for the proposed GUTS authority schema.

This pure evaluator is intentionally separate from database IO / route handlers.
It assumes that caller fetched *verified* actor, target, assignment, authority
and policy records from a consistent database snapshot. It never accepts a
claimed role or department from browser-submitted data.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Mapping, Sequence

VALID_SCOPES = {"ORGANIZATION", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE", "POSITION", "ROLE", "EMPLOYEE"}
ORG_LEVELS = ("field_id", "department_id", "division_id", "route_id")
ORG_SUBJECT_DEPTH = {"FIELD": 1, "DEPARTMENT": 2, "DIVISION": 3, "ROUTE": 4}


@dataclass(frozen=True)
class Identity:
    employee_code: str
    role_id: int | None = None
    position_id: int | None = None
    field_id: int | None = None
    department_id: int | None = None
    division_id: int | None = None
    route_id: int | None = None
    active: bool = True


@dataclass(frozen=True)
class Assignment:
    assignment_id: str
    policy_id: str
    auth_id: str
    subject_type: str
    subject_id: str
    status: str = "ACTIVE"
    effective_from: date | None = None
    effective_to: date | None = None
    overrides_json: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Authority:
    auth_id: str
    auth_scope: str
    scope_json: Mapping[str, Any]
    active: bool = True


@dataclass(frozen=True)
class Policy:
    policy_id: str
    rules_json: Mapping[str, Any]
    protected_rules_json: Mapping[str, Any] = field(default_factory=dict)
    status: str = "ACTIVE"


@dataclass(frozen=True)
class Decision:
    result: str
    reason: str
    assignment_id: str | None = None


def valid_org_path(identity: Identity) -> bool:
    missing_parent = False
    for level in ORG_LEVELS:
        if getattr(identity, level) is None:
            missing_parent = True
        elif missing_parent:
            return False
    return True


def _target_below_subject(actor: Identity, target: Identity, subject_type: str) -> bool:
    depth = ORG_SUBJECT_DEPTH.get(subject_type)
    if depth is None:
        return True
    return all(
        getattr(actor, level) is not None
        and getattr(actor, level) == getattr(target, level)
        for level in ORG_LEVELS[:depth]
    )


def _subject_matches(actor: Identity, assignment: Assignment) -> bool:
    mapping = {
        "EMPLOYEE": actor.employee_code,
        "ROLE": actor.role_id,
        "POSITION": actor.position_id,
        "FIELD": actor.field_id,
        "DEPARTMENT": actor.department_id,
        "DIVISION": actor.division_id,
        "ROUTE": actor.route_id,
    }
    actual = mapping.get(assignment.subject_type)
    return actual is not None and str(actual) == str(assignment.subject_id)


def _target_in_scope(target: Identity, auth: Authority) -> bool:
    if not auth.active or auth.auth_scope not in VALID_SCOPES:
        return False
    selectors = auth.scope_json
    if not isinstance(selectors, Mapping):
        return False
    attr = {
        "ORGANIZATION": None,
        "FIELD": target.field_id,
        "DEPARTMENT": target.department_id,
        "DIVISION": target.division_id,
        "ROUTE": target.route_id,
        "POSITION": target.position_id,
        "ROLE": target.role_id,
        "EMPLOYEE": target.employee_code,
    }[auth.auth_scope]
    if selectors.get("all") is True and set(selectors) == {"all"}:
        return auth.auth_scope == "ORGANIZATION" or attr is not None
    if set(selectors) != {"ids"} or not isinstance(selectors["ids"], list) or not selectors["ids"]:
        return False
    if attr is None:  # no canonical organization_id supplied by current model
        return False
    return str(attr) in {str(v) for v in selectors["ids"]}


def _allows(policy: Policy, resource: str, operation: str, changed_fields: set[str]) -> bool:
    rules = policy.rules_json
    if not isinstance(rules, Mapping):
        return False
    if not any(g.get("resource") == resource and operation in g.get("actions", []) for g in rules.get("grants", []) if isinstance(g, Mapping)):
        return False
    allowed_fields = rules.get("conditions", {}).get("allowed_fields")
    if allowed_fields is not None and not changed_fields.issubset(set(allowed_fields)):
        return False
    return True


def policy_date(value):
    """Normalize legacy textual DATE values and native database dates."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise ValueError("Invalid policy date")


def decide(*, actor: Identity, target: Identity, resource: str, operation: str,
           day: date, assignments: Sequence[Assignment], authorities: Mapping[str, Authority],
           policies: Mapping[str, Policy], changed_fields: Sequence[str] = (),
           is_independent_approval: bool = False) -> Decision:
    """Fail closed. Approval is never treated as authorization by itself.

    High-risk operations (policy create/assign, approval, deletion) should also
    pass through a transactional workflow enforcing grant ceiling and independent
    approval. The standalone evaluator intentionally refuses policy mutation.
    """
    if not actor.active or not target.active:
        return Decision("DENY", "Inactive actor or target")
    if not valid_org_path(actor) or not valid_org_path(target):
        return Decision("DENY", "Actor or target has an incomplete organization path")
    if (resource == "policy" and operation != "read") or (resource == "action" and operation in {"approve", "reject"}):
        return Decision("DENY", "Privileged workflow must verify independent approval, grant ceiling, and current transaction state")
    if resource == "employee" and operation == "delete":
        return Decision("DENY", "Employee deletion requires an independently validated approval workflow")
    try:
        day = policy_date(day)
        if day is None:
            raise ValueError("Missing work date")
    except (TypeError, ValueError):
        return Decision("DENY", "Invalid work date")
    for assignment in assignments:
        try:
            start = policy_date(assignment.effective_from)
            end = policy_date(assignment.effective_to)
        except (TypeError, ValueError):
            continue
        if assignment.status != "ACTIVE" or (start is not None and day < start) or (end is not None and day > end):
            continue
        if not _subject_matches(actor, assignment):
            continue
        if not _target_below_subject(actor, target, assignment.subject_type):
            continue
        auth, policy = authorities.get(assignment.auth_id), policies.get(assignment.policy_id)
        if not auth or not policy or policy.status != "ACTIVE" or not _target_in_scope(target, auth):
            continue
        if not _allows(policy, resource, operation, set(changed_fields)):
            continue
        cond = assignment.overrides_json.get("conditions", {})
        override_fields = cond.get("allowed_fields") if isinstance(cond, Mapping) else None
        if override_fields is not None and not set(changed_fields).issubset(set(override_fields)):
            continue
        # Unknown override keys are not silently trusted / ignored.
        if set(assignment.overrides_json) - {"conditions", "approval"}:
            continue
        if cond and set(cond) - {"allowed_fields"}:
            continue
        if policy.rules_json.get("conditions", {}).get("require_active_employment") and not target.active:
            continue
        if policy.rules_json.get("obligations", {}).get("approval") or assignment.overrides_json.get("approval", {}).get("required"):
            return Decision("REQUIRE_APPROVAL", "Independent approval must be verified before execution", assignment.assignment_id)
        return Decision("ALLOW", "Applicable active policy and matching target scope", assignment.assignment_id)
    return Decision("DENY", "No eligible assignment, policy and authority scope")
