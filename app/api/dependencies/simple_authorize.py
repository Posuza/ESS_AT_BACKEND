"""Simple role/scope authorization facade for core attendance endpoints."""
from .decorators.simple_authorization import (
    employee_required as employee,
    team_required as team,
    hr_required as hr,
    hr_read_required as hr_read,
    admin_required as admin,
)

__all__ = ["employee", "team", "hr", "hr_read", "admin"]


def attendance_action(actor, action_code):
    """Authorize only the signed-in active employee's supported punch action.

    Endpoint ownership checks and all schedule/location validations remain mandatory.
    The legacy decision shape is reused for audit logging, not policy evaluation.
    """
    from .authorization.runtime import ActionDecision

    if action_code not in {"attendance.checkin", "attendance.checkout"}:
        return ActionDecision("DENY", "Unsupported attendance action", action_code)
    if actor is None or actor.is_active not in (True, 1):
        return ActionDecision("DENY", "Active employee required", action_code)
    return ActionDecision("ALLOW", "Simple authenticated employee access", action_code)


__all__.append("attendance_action")
