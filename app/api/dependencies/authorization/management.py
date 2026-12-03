"""Reusable route guards built on the application's authorization rules."""

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from ..authentication.employee import get_current_employee
from ..resources.database import get_db
from app.models.employees import Employees
from app.models.roles import Role
from app.core.registries import dependencies_message as messages


def require_management_actor(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    """Require a signed-in employee with access to the management workspace."""
    role = db.get(Role, actor.role_id)
    name = (
        " ".join(role.role_name.strip().lower().replace("_", " ").replace("-", " ").split())
        if role else ""
    )
    allowed = (
        name in {
            "admin", "super admin", "team lead", "head of department",
            "hr", "human resources", "supervisor", "manager", "director",
        }
        or name.startswith(("hr ", "human resources "))
        or name.endswith((" supervisor", " manager", " director"))
    )
    if not allowed:
        raise HTTPException(status_code=403, detail=messages.MANAGEMENT_ACTOR_REQUIRED)
    return actor



# Old import path remains available, without maintaining a second wrapper.
_check_management_actor = require_management_actor


def management_actor_required(func):
    from ..decorators import management_actor_required as decorate
    return decorate(func)
