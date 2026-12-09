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


def can_update_hr_employee(db, actor, target):
    """Static HR write gate; never expand the existing employee scope."""
    from app.models.roles import Role
    from .authorization.management_scope import hr_visible_employee_codes

    if actor is None or target is None or not actor.is_active or not target.is_active:
        return False
    role = db.get(Role, actor.role_id)
    target_role = db.get(Role, target.role_id)
    if not role or not target_role:
        return False
    name = role.role_name.strip().lower()
    if target.role_id == 90 or target_role.role_name.strip().lower() in {"admin", "super admin", "hr"}:
        return False
    if not can_manage_hr(db, actor):
        return False
    if name in {"admin", "super admin"}:
        return True
    return target.employee_code in hr_visible_employee_codes(db, actor)


__all__.append("can_update_hr_employee")


def can_manage_hr(db, actor):
    """HR management requires an explicit HR/admin role and existing HR scope."""
    from app.models.roles import Role
    from .authorization.management_scope import can_view_hr_workspace
    if actor is None or not actor.is_active:
        return False
    role = db.get(Role, actor.role_id)
    return bool(role and role.role_name.strip().lower() in {"hr", "admin", "super admin"}
                and can_view_hr_workspace(db, actor))


__all__.append("can_manage_hr")
