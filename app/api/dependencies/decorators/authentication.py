"""Identity requirements declared on HTTP endpoints."""
from inspect import signature

from ..authentication.employee import get_current_employee
from .common import _gate


def active_employee_required(func=None, *, parameter=None, audit=False):
    """Require a signed-in active employee, optionally injecting their ORM row.

    `audit` is accepted for V1/V2 compatibility; identity is now always audited.
    """
    def decorate(handler):
        params = signature(handler).parameters
        selected = parameter or next((name for name in ("current_employee", "actor")
                                      if name in params), None)
        return _gate(get_current_employee, selected)(handler)

    return decorate if func is None else decorate(func)
