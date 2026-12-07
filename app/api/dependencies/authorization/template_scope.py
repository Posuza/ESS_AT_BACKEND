"""Reusable templates are not employee schedule assignments."""
from fastapi import HTTPException
from .management_scope import resolve_management_scope, visible_management_employee_codes

def require_template_user(actor):
    if not actor or not actor.is_active:
        raise HTTPException(403, "Inactive account")

def template_owner_codes(db, actor):
    require_template_user(actor)
    scope = resolve_management_scope(db, actor)
    if scope and scope.kind == "ALL":
        return None
    return {actor.employee_code, *visible_management_employee_codes(db, actor, team_only=True)}

def can_manage_template(db, actor, creator):
    owners = template_owner_codes(db, actor)
    return owners is None or creator in owners

def require_template_owner(db, actor, creator):
    if not can_manage_template(db, actor, creator):
        raise HTTPException(403, "Only your own or authorized team templates may be modified")
