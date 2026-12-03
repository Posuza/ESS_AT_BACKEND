"""Load active, validated policy assignments and authorities for authorization."""
from __future__ import annotations

import json
from sqlalchemy import select
from sqlalchemy.orm import Session

from .evaluator import Assignment, Authority, Policy
from app.models.authority import AuthorityRecord
from app.models.policy import PolicyRecord
from app.models.policy_assignment import PolicyAssignmentRecord

def load_active_context(db: Session) -> tuple[list[Assignment], dict[str, Authority], dict[str, Policy]]:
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
