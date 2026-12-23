"""Compatibility imports for workspace authorization services."""
from app.services.authorization.workspace_scope import (
    resolve_workspace_scope, visible_workspace_employee_codes, can_manage_workspace_employee,
)
from app.services.authorization.team_scope import ManagementScope, resolve_management_scope, management_employee_filter
from app.services.authorization.hr_scope import can_manage_hr
