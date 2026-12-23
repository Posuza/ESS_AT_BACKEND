"""Temporary compatibility for legacy imports; implementation lives in dependencies.hr."""
from app.api.dependencies.hr import (
    HR_DEPARTMENT_ID, HR_DIVISION_ID, is_hr_member, can_view_hr_workspace, can_manage_hr, can_update_hr_employee, hr_visible_employee_codes,
)
