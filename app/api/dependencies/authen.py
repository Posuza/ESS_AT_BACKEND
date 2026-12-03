"""Short endpoint authentication decorators; use as ``@authen.employee``."""
from .decorators.authentication import active_employee_required

employee = active_employee = active_employee_required

__all__ = ["employee", "active_employee", "active_employee_required"]
