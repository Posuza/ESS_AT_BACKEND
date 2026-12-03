"""Public decorator API. Endpoint checks are resolved through native FastAPI DI."""
from .authentication import active_employee_required
from .authorization import (
    admin_required, hr_required, roles_required, permissions_required,
    action_required, management_scope_required, hr_scope_required,
    management_actor_required, route_access_required,
)
from .injection import guard_required, inject_dependency
from .legacy import (
    require_employee, require_admin_access, require_hr_access, require_roles,
    require_permission, require_team_manager, require_action,
)

__all__ = [
    "active_employee_required", "admin_required", "hr_required", "roles_required",
    "permissions_required", "action_required", "management_scope_required",
    "hr_scope_required", "management_actor_required", "route_access_required",
    "guard_required", "inject_dependency", "require_employee", "require_admin_access",
    "require_hr_access", "require_roles", "require_permission", "require_team_manager",
    "require_action",
]
