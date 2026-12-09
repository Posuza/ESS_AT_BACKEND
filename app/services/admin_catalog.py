"""Read-only queries and display projections for the admin catalog."""
from __future__ import annotations

import json

from sqlalchemy import String, cast, select
from sqlalchemy.orm import Session

from app.models.action_log import ActionLogRecord
from app.models.action_registry import ActionRegistryRecord
from app.models.authority import AuthorityRecord
from app.models.departments import Department
from app.models.divisions import Divisions
from app.models.employees import Employees
from app.models.fields import Field
from app.models.policy import PolicyRecord
from app.models.policy_assignment import PolicyAssignmentRecord
from app.models.positions import Position
from app.models.roles import Role
from app.models.route import Route
from app.models.shift_template import ShiftTemplate
from app.schemas.admin_catalog import AdminCatalogSection


def _json_object(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _catalog_query(section: AdminCatalogSection):
    if section == "employees":
        return (
            select(
                Employees.employee_code, Employees.first_name, Employees.last_name,
                Employees.email, Employees.is_active, Role.role_name, Field.field_name,
                Department.department_name, Divisions.division_name, Route.route_name,
            )
            .outerjoin(Role, Role.role_id == Employees.role_id)
            .outerjoin(Field, Field.field_id == Employees.field_id)
            .outerjoin(Department, Department.department_id == Employees.department_id)
            .outerjoin(Divisions, Divisions.division_id == Employees.division_id)
            .outerjoin(Route, Route.route_id == Employees.routes_id)
            .order_by(Employees.employee_code)
            .limit(500)
        )
    if section == "policies":
        return select(
            PolicyRecord.policy_id, PolicyRecord.policy_code, PolicyRecord.policy_name,
            PolicyRecord.policy_level, PolicyRecord.policy_category,
            PolicyRecord.rules_json, PolicyRecord.version, PolicyRecord.status,
        ).order_by(PolicyRecord.policy_id).limit(500)
    if section == "assignments":
        return (
            select(
                PolicyAssignmentRecord.assignment_id, PolicyAssignmentRecord.subject_type,
                PolicyAssignmentRecord.subject_id, PolicyAssignmentRecord.policy_id,
                PolicyRecord.policy_code, PolicyRecord.policy_name, PolicyRecord.policy_category,
                PolicyAssignmentRecord.auth_id, AuthorityRecord.auth_name,
                AuthorityRecord.auth_scope, AuthorityRecord.scope_json,
                PolicyAssignmentRecord.status,
                PolicyAssignmentRecord.effective_from, PolicyAssignmentRecord.effective_to,
                PolicyAssignmentRecord.assigned_by, PolicyAssignmentRecord.approved_by,
            )
            .outerjoin(PolicyRecord, PolicyRecord.policy_id == PolicyAssignmentRecord.policy_id)
            .outerjoin(AuthorityRecord, AuthorityRecord.auth_id == PolicyAssignmentRecord.auth_id)
            .order_by(PolicyAssignmentRecord.assignment_id)
            .limit(500)
        )
    if section == "authorities":
        return select(
            AuthorityRecord.auth_id, AuthorityRecord.auth_name,
            AuthorityRecord.auth_scope, AuthorityRecord.scope_json,
            AuthorityRecord.description, AuthorityRecord.active,
        ).order_by(AuthorityRecord.auth_id).limit(500)
    if section == "action-registry":
        return select(
            ActionRegistryRecord.action_id, ActionRegistryRecord.action_code,
            ActionRegistryRecord.action_name, ActionRegistryRecord.resource_type,
            ActionRegistryRecord.action_json, ActionRegistryRecord.sensitivity,
            ActionRegistryRecord.is_active,
        ).order_by(ActionRegistryRecord.action_code).limit(500)
    return select(
        ActionLogRecord.event_id, ActionLogRecord.action_code,
        ActionLogRecord.event_type, ActionLogRecord.actor_employee_code,
        ActionLogRecord.target_employee_code, ActionLogRecord.policy_id,
        ActionLogRecord.policy_assignment_id, ActionLogRecord.authority_id,
        ActionLogRecord.details_json, ActionLogRecord.decision,
        ActionLogRecord.occurred_at,
    ).order_by(ActionLogRecord.occurred_at.desc(), ActionLogRecord.event_id.desc()).limit(500)


def _subject_names(db: Session) -> dict[tuple[str, str], str]:
    names: dict[tuple[str, str], str] = {}
    for code, first, last in db.execute(
        select(Employees.employee_code, Employees.first_name, Employees.last_name)
    ):
        names[("EMPLOYEE", str(code))] = f"{first} {last}".strip()
    for kind, id_column, name_column in (
        ("ROLE", Role.role_id, Role.role_name),
        ("POSITION", Position.position_id, Position.position_name),
        ("FIELD", Field.field_id, Field.field_name),
        ("DEPARTMENT", Department.department_id, Department.department_name),
        ("DIVISION", Divisions.division_id, Divisions.division_name),
        ("ROUTE", Route.route_id, Route.route_name),
    ):
        for identifier, name in db.execute(select(id_column, name_column)):
            names[(kind, str(identifier))] = name
    return names


def _describe_scope(row: dict, names: dict[tuple[str, str], str]) -> None:
    scope = _json_object(row.pop("scope_json", None))
    ids = scope.get("ids")
    if scope.get("all") is True and set(scope) == {"all"}:
        row["scope_targets"] = "ALL"
    elif isinstance(ids, list) and set(scope) == {"ids"}:
        row["scope_targets"] = ", ".join(
            f"{names[(row['auth_scope'], str(item))]} ({item})"
            if (row["auth_scope"], str(item)) in names else str(item)
            for item in ids
        ) or "NONE"
    else:
        row["scope_targets"] = "INVALID"


def get_catalog_rows(db: Session, section: AdminCatalogSection) -> list[dict]:
    rows = [dict(row) for row in db.execute(_catalog_query(section)).mappings()]
    names = _subject_names(db) if section in {"assignments", "authorities"} else {}
    for row in rows:
        if section == "policies":
            rules = _json_object(row.pop("rules_json", None))
            grants = rules.get("grants", [])
            row["allowed_actions"] = ", ".join(
                f"{grant['resource']}.{operation}"
                for grant in grants if isinstance(grant, dict) and isinstance(grant.get("resource"), str)
                for operation in (grant.get("actions") if isinstance(grant.get("actions"), list) else [])
                if isinstance(operation, str)
            ) if isinstance(grants, list) else ""
            row["approval_route"] = rules.get("approval_route") if isinstance(rules.get("approval_route"), str) else None
            row["simulation_only"] = rules.get("simulation_only") is True
        elif section == "authorities":
            _describe_scope(row, names)
        elif section == "assignments":
            row["subject_name"] = names.get((row["subject_type"], str(row["subject_id"])))
            _describe_scope(row, names)
        elif section == "action-registry":
            definition = _json_object(row.pop("action_json", None))
            row["operation"] = definition.get("operation") if isinstance(definition.get("operation"), str) else None
            row["simulation_only"] = definition.get("simulation_only") is True or ".simulate_" in row["action_code"]
        elif section == "action-logs":
            details = _json_object(row.pop("details_json", None))
            for key in ("actor_name", "target_name", "policy_name", "authority_name",
                        "schedule_name", "shift_name"):
                row[key] = details.get(key + "_at_event")
            row["simulation_only"] = details.get("simulation_only") is True
    return rows


def get_admin_workspace_data(db: Session, actor_code: str) -> dict:
    shifts = [dict(row) for row in db.execute(
        select(
            ShiftTemplate.shift_id, ShiftTemplate.shift_name, ShiftTemplate.shift_code,
            cast(ShiftTemplate.start_time, String).label("start_time"),
            cast(ShiftTemplate.end_time, String).label("end_time"), ShiftTemplate.is_active,
            ShiftTemplate.effective_from, ShiftTemplate.effective_to,
        ).where(ShiftTemplate.mark_flag.is_(False)).order_by(ShiftTemplate.shift_id).limit(500)
    ).mappings()]
    return {
        "actor": actor_code,
        "employees": get_catalog_rows(db, "employees"),
        "shifts": shifts,
        "policies": get_catalog_rows(db, "policies"),
        "assignments": get_catalog_rows(db, "assignments"),
        "authorities": get_catalog_rows(db, "authorities"),
        "action_registry": get_catalog_rows(db, "action-registry"),
    }
