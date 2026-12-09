"""Simple role/scope authorization facade for core attendance endpoints."""
from .decorators.simple_authorization import (
    employee_required as employee,
    team_required as team,
    hr_required as hr,
    hr_read_required as hr_read,
    admin_required as admin,
)

__all__ = ["employee", "team", "hr", "hr_read", "admin"]
