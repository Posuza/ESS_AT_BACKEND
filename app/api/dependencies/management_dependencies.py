"""Reusable route guards built on the application's authorization rules."""

import inspect
from functools import wraps

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_employee
from app.core import get_db
from app.models.employees import Employees
from app.models.roles import Role


def _check_management_actor(
    db: Session = Depends(get_db),
    actor: Employees = Depends(get_current_employee),
) -> Employees:
    """Require a signed-in employee with access to the management workspace."""
    role = db.get(Role, actor.role_id)
    name = " ".join(role.role_name.strip().lower().replace("_", " ").replace("-", " ").split()) if role else ""
    allowed = (
        name in {"admin", "super admin", "team lead", "head of department", "hr", "human resources", "supervisor", "manager", "director"}
        or name.startswith(("hr ", "human resources "))
        or name.endswith((" supervisor", " manager", " director"))
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="Management attendance access required")
    return actor


def management_actor_required(func):
    """Check management access before a route runs.

    The route must receive ``db`` and ``actor`` through FastAPI dependencies.
    """
    if inspect.iscoroutinefunction(func):
        @wraps(func)
        async def async_wrapper(*args, **kwargs):
            _check_management_actor(db=kwargs["db"], actor=kwargs["actor"])
            return await func(*args, **kwargs)

        return async_wrapper

    @wraps(func)
    def sync_wrapper(*args, **kwargs):
        _check_management_actor(db=kwargs["db"], actor=kwargs["actor"])
        return func(*args, **kwargs)

    return sync_wrapper
