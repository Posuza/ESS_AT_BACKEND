from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.employees import Employees


def is_employee_active(db: Session, employee_code: str) -> bool:
    return db.scalar(
        select(Employees.employee_code).where(
            Employees.employee_code == employee_code,
            Employees.is_active.is_(True),
        )
    ) is not None
