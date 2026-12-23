"""System administrator role check."""
from sqlalchemy.orm import Session
from app.models.employees import Employees
from app.models.roles import Role


def is_admin(db: Session, actor: Employees) -> bool:
    role = db.get(Role, actor.role_id)
    return role is not None and role.role_name.strip().lower().replace("_", " ") in {"admin", "super admin"}
