"""Current self attendance action check."""

from app.services.policy_runtime.runtime import ActionDecision


def attendance_action(actor, action_code):
    if action_code not in {"attendance.checkin", "attendance.checkout"}:
        return ActionDecision("DENY", "Unsupported attendance action", action_code)
    if actor is None or actor.is_active not in (True, 1):
        return ActionDecision("DENY", "Active employee required", action_code)
    return ActionDecision("ALLOW", "Simple authenticated employee access", action_code)
