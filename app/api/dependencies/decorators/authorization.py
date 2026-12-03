"""Authorization requirements declared on HTTP endpoints."""
from ..authorization.actions import require_registered_action
from ..authorization.management import require_management_actor
from ..authorization.permissions import require_permissions
from ..authorization.roles import require_admin, require_hr_or_admin, require_role
from ..authorization.scopes import require_hr_scope, require_management_scope, require_team_scope
from ..authorization.route_access import ROUTE_ACCESS, require_governance_read
from .common import _gate, _names, _optional_decorator
from .injection import guard_required


def admin_required(func=None, *, parameter=None, dependency=None):
    """Require administrator access. The role set is defined in role_guard."""
    return _optional_decorator(dependency if dependency is not None else require_admin,
                               func, parameter=parameter)


def hr_required(func=None, *, parameter=None, dependency=None):
    """Require HR or administrator access (not a policy grant)."""
    return _optional_decorator(dependency if dependency is not None else require_hr_or_admin,
                               func, parameter=parameter)


def roles_required(*roles, parameter=None):
    return _gate(require_role(*_names(roles)), parameter)


def permissions_required(*permissions, parameter=None):
    return _gate(require_permissions(*_names(permissions)), parameter)


def action_required(code, resource, operation, *, organization_wide=False, parameter=None):
    """Check a self-targeted registered action. Check other targets in the service."""
    if (code, resource, operation, organization_wide) == ("policy.read", "policy", "read", True):
        dependency = require_governance_read
    else:
        dependency = require_registered_action(code, resource, operation,
                                               organization_wide=organization_wide)
    return _gate(dependency, parameter)


def management_scope_required(func=None, *, team_only=True, parameter=None):
    dependency = require_team_scope if team_only else require_management_scope(team_only=False)
    return _optional_decorator(dependency, func, parameter=parameter)


def hr_scope_required(func=None, *, parameter=None):
    return _optional_decorator(require_hr_scope, func, parameter=parameter)


def management_actor_required(func=None, *, parameter=None):
    return _optional_decorator(require_management_actor, func, parameter=parameter)


def route_access_required(name):
    """Apply all guards from a named router-access rule to one endpoint."""
    guards = ROUTE_ACCESS[name]

    def decorate(handler):
        for guard in guards:
            handler = guard_required(guard.dependency)(handler)
        return handler

    return decorate
