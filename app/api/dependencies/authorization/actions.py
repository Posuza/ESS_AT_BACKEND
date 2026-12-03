"""Action switch, policy assignment, and authority scope checks."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..authentication.employee import get_current_employee
from .context import load_active_context
from .evaluator import decide
from .runtime import _identity
from ..resources.database import get_db
from app.core.registries import dependencies_message as messages
from app.models.action_registry import ActionRegistryRecord
from app.models.employees import Employees


def check_registered_action(
    db: Session,
    actor: Employees,
    target: Employees,
    *,
    code: str,
    resource: str,
    operation: str,
    changed_fields: tuple[str, ...] = (),
    organization_wide: bool = False,
) -> None:
    """Deny unless the action is active and one active policy/authority grants it."""
    action = db.scalar(
        select(ActionRegistryRecord).where(ActionRegistryRecord.action_code == code)
    )
    if action is None or not action.is_active:
        raise HTTPException(status_code=403, detail=messages.ACTION_INACTIVE.format(code=code))
    try:
        definition = json.loads(action.action_json)
    except (TypeError, ValueError):
        raise HTTPException(status_code=403, detail=messages.ACTION_INVALID)
    if (
        not isinstance(definition, dict)
        or definition.get("resource") != resource
        or definition.get("operation") != operation
    ):
        raise HTTPException(status_code=403, detail=messages.ACTION_MISMATCH)
    if action.default_approval not in {"NONE", "BY_POLICY", "REQUIRED"}:
        raise HTTPException(status_code=403, detail=messages.ACTION_INVALID_APPROVAL)
    if action.default_approval == "REQUIRED":
        raise HTTPException(status_code=403, detail=messages.ACTION_APPROVAL_REQUIRED)

    assignments, authorities, policies = load_active_context(db)
    if organization_wide:
        assignments = [
            assignment for assignment in assignments
            if (authority := authorities.get(assignment.auth_id)) is not None
            and authority.auth_scope == "ORGANIZATION"
            and authority.scope_json == {"all": True}
        ]
    verdict = decide(
        actor=_identity(actor),
        target=_identity(target),
        resource=resource,
        operation=operation,
        day=datetime.now(ZoneInfo("Asia/Bangkok")).date(),
        assignments=assignments,
        authorities=authorities,
        policies=policies,
        changed_fields=changed_fields,
    )
    if verdict.result != "ALLOW":
        raise HTTPException(
            status_code=403,
            detail=messages.ACTION_DENIED.format(code=code, reason=verdict.reason),
        )


def require_registered_action(
    code: str,
    resource: str,
    operation: str,
    *,
    organization_wide: bool = False,
):
    """FastAPI dependency for self-targeted actions."""
    def check(
        db: Session = Depends(get_db),
        actor: Employees = Depends(get_current_employee),
    ) -> Employees:
        check_registered_action(
            db, actor, actor,
            code=code,
            resource=resource,
            operation=operation,
            organization_wide=organization_wide,
        )
        return actor

    return check
