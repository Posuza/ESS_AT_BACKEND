"""Short endpoint authorization decorators; all checks use the V5 guards."""
from .decorators.authorization import (
    action_required,
    admin_required,
    hr_required,
    hr_scope_required,
    management_actor_required,
    management_scope_required,
    permissions_required,
    roles_required,
    route_access_required,
)

admin = admin_required
hr = hr_required
role = roles = roles_required
permission = permissions = permissions_required
action = action_required
management_scope = management_scope_required
management_actor = management_actor_required
hr_scope = hr_scope_required
route_access = route_access_required

__all__ = [
    "admin", "hr", "role", "roles", "permission", "permissions", "action",
    "management_scope", "management_actor", "hr_scope", "route_access",
]
