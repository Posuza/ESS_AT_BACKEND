"""Reusable templates are not employee schedule assignments."""
from fastapi import HTTPException
from .management_scope import resolve_management_scope, visible_management_employee_codes

def require_template_user(actor):
    if not actor or not actor.is_active:
        raise HTTPException(403, "Inactive account")

def template_owner_codes(db, actor, *, mode=None):
    require_template_user(actor)
    if mode == 'hr':
        from ..simple_authorize import can_manage_hr
        if not can_manage_hr(db, actor):
            raise HTTPException(403, 'HR management required')
        return None
    if mode == 'team':
        if resolve_management_scope(db, actor, team_only=True) is None:
            raise HTTPException(403, 'Team management required')
        return {actor.employee_code, *visible_management_employee_codes(db, actor, team_only=True)}
    scope = resolve_management_scope(db, actor)
    if scope and scope.kind == "ALL":
        return None
    return {actor.employee_code, *visible_management_employee_codes(db, actor, team_only=True)}

def can_manage_template(db, actor, creator, *, mode=None):
    owners = template_owner_codes(db, actor, mode=mode)
    return owners is None or creator in owners

def require_template_owner(db, actor, creator, *, mode=None):
    if not can_manage_template(db, actor, creator, mode=mode):
        raise HTTPException(403, "Only your own or authorized team templates may be modified")
