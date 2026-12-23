"""Temporary compatibility for legacy imports."""
from app.api.dependencies.common.workspace_access import (
    resolve_workspace_scope, visible_workspace_employee_codes, can_manage_workspace_employee,
    ManagementScope, resolve_management_scope, management_employee_filter, can_manage_hr,
)
