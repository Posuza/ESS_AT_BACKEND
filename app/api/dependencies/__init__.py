"""Stable endpoint-facing dependency API.

Lazy exports avoid loading FastAPI adapters when a pure policy evaluator is
imported by a service, worker or standalone test.
"""
from importlib import import_module

_EXPORTS = {
    'ROUTE_ACCESS': 'authorization.route_access',
    'action_required': 'decorators',
    'active_employee_required': 'decorators',
    'admin_required': 'decorators',
    'check_registered_action': 'authorization.actions',
    'get_current_employee': 'authentication.employee',
    'get_db': 'resources.database',
    'guard_required': 'decorators',
    'hr_required': 'decorators',
    'hr_scope_required': 'decorators',
    'management_actor_required': 'decorators',
    'management_scope_required': 'decorators',
    'permissions_required': 'decorators',
    'require_admin': 'authorization.roles',
    'require_hr_or_admin': 'authorization.roles',
    'require_hr_scope': 'authorization.scopes',
    'require_management_actor': 'authorization.management',
    'require_management_scope': 'authorization.scopes',
    'require_permissions': 'authorization.permissions',
    'require_registered_action': 'authorization.actions',
    'require_role': 'authorization.roles',
    'require_team_scope': 'authorization.scopes',
    'roles_required': 'decorators',
    'route_access_required': 'decorators',
}

_NAMESPACES = {"authen", "authorize"}

__all__ = list(_EXPORTS) + sorted(_NAMESPACES)


def __getattr__(name):
    if name in _NAMESPACES:
        value = import_module(f"{__name__}.{name}")
        globals()[name] = value
        return value
    if name not in _EXPORTS:
        raise AttributeError(name)
    value = getattr(import_module(f"{__name__}.{_EXPORTS[name]}"), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
