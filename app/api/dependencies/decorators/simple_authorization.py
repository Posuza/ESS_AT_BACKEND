"""Explicit role/scope guards for core attendance operations.

Legacy policy and action decorators remain in authorization.py.
These guards never grant access to an unauthenticated employee.
"""
from ..authentication.employee import get_current_employee
from ..authorization.roles import require_admin, require_hr_or_admin
from ..authorization.scopes import require_team_scope, require_hr_scope
from .authentication import active_employee_required
from .common import _optional_decorator


employee_required = active_employee_required


def team_required(func=None, *, parameter=None):
    return _optional_decorator(require_team_scope, func, parameter=parameter)


def hr_required(func=None, *, parameter=None):
    return _optional_decorator(require_hr_or_admin, func, parameter=parameter)


def hr_read_required(func=None, *, parameter=None):
    return _optional_decorator(require_hr_scope, func, parameter=parameter)


def admin_required(func=None, *, parameter=None):
    return _optional_decorator(require_admin, func, parameter=parameter)
