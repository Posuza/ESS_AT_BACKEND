from __future__ import annotations

from datetime import date, datetime, time
from typing import Literal, TypeAlias

from pydantic import BaseModel, ConfigDict


AdminCatalogSection = Literal[
    "employees",
    "policies",
    "assignments",
    "authorities",
    "action-registry",
    "action-logs",
]


class CatalogItem(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmployeeCatalogItem(CatalogItem):
    employee_code: str
    first_name: str
    last_name: str
    email: str | None
    is_active: bool
    role_name: str | None
    field_name: str | None
    department_name: str | None
    division_name: str | None
    route_name: str | None


class PolicyCatalogItem(CatalogItem):
    policy_id: int
    policy_code: str
    policy_name: str
    policy_level: str
    policy_category: str
    version: int
    status: str
    allowed_actions: str
    approval_route: str | None
    simulation_only: bool


class PolicyAssignmentCatalogItem(CatalogItem):
    assignment_id: str
    subject_type: str
    subject_id: str
    subject_name: str | None
    policy_id: int
    policy_code: str | None
    policy_name: str | None
    policy_category: str | None
    auth_id: str
    auth_name: str | None
    auth_scope: str | None
    scope_targets: str
    status: str
    effective_from: date
    effective_to: date | None
    assigned_by: str
    approved_by: str | None


class AuthorityCatalogItem(CatalogItem):
    auth_id: str
    auth_name: str
    auth_scope: str
    scope_targets: str
    description: str | None
    active: bool


class ActionRegistryCatalogItem(CatalogItem):
    action_id: str
    action_code: str
    action_name: str
    resource_type: str
    sensitivity: str
    is_active: bool
    operation: str | None
    simulation_only: bool


class ActionLogCatalogItem(CatalogItem):
    event_id: str
    action_code: str
    event_type: str
    actor_employee_code: str
    target_employee_code: str | None
    policy_id: int | None
    policy_assignment_id: str | None
    authority_id: str | None
    decision: str
    occurred_at: str
    actor_name: str | None
    target_name: str | None
    policy_name: str | None
    authority_name: str | None
    schedule_name: str | None
    shift_name: str | None
    simulation_only: bool


AdminCatalogItem: TypeAlias = (
    EmployeeCatalogItem
    | PolicyCatalogItem
    | PolicyAssignmentCatalogItem
    | AuthorityCatalogItem
    | ActionRegistryCatalogItem
    | ActionLogCatalogItem
)


class ShiftCatalogItem(CatalogItem):
    group_shift_code: str
    version: str
    work_period: str
    duration_type: int
    shift_name: str
    plan_check_in: time
    plan_check_out: time
    ot_type: str
    ot_duration: int | None
    effective_at: datetime
    terminated_at: datetime | None
    is_used: bool
    is_active: bool
    created_by: str
    created_at: datetime
    updated_by: str | None
    updated_at: datetime | None


class AdminWorkspaceResponse(BaseModel):
    actor: str
    employees: list[EmployeeCatalogItem]
    shifts: list[ShiftCatalogItem]
    policies: list[PolicyCatalogItem]
    assignments: list[PolicyAssignmentCatalogItem]
    authorities: list[AuthorityCatalogItem]
    action_registry: list[ActionRegistryCatalogItem]
