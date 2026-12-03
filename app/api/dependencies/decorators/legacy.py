"""V1 decorator names retained as adapters, without duplicate guard logic."""
from .authentication import active_employee_required
from .authorization import (admin_required, hr_required, roles_required, permissions_required, management_scope_required, action_required)


def require_employee(func=None, *, parameter="actor", audit=False):
    return active_employee_required(func, parameter=parameter, audit=audit)


def require_admin_access(dependency, *, parameter="actor"):
    return admin_required(dependency=dependency, parameter=parameter)


def require_hr_access(dependency, *, parameter="actor"):
    return hr_required(dependency=dependency, parameter=parameter)


def require_roles(*roles, parameter="actor"):
    return roles_required(*roles, parameter=parameter)


def require_permission(*permissions, parameter="actor"):
    return permissions_required(*permissions, parameter=parameter)


def require_team_manager(func=None, *, parameter="actor", team_only=True):
    return management_scope_required(func, parameter=parameter, team_only=team_only)


def require_action(code, resource, operation, *, organization_wide=False, parameter="actor"):
    return action_required(code, resource, operation, organization_wide=organization_wide,
                           parameter=parameter)
