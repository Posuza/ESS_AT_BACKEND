"""Temporary compatibility for legacy imports; implementation lives in dependencies.team."""
from app.api.dependencies.team import (
    ScopeKind, HR_ADMIN_ROLES, TEAM_SCOPE_BY_GROUP, ManagementScope, _valid_id, mapped_team_scope, resolve_management_scope, management_employee_filter, visible_management_employee_codes, can_manage_employee,
)
