from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column, synonym

from app.core.constants import DBConstants
from app.core.orm import Base


class CheckpointAssignmentChange(Base):
    __tablename__ = "at_assignment_change_log"

    assignment_change_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    checkpoint_assignment_change_id = synonym("assignment_change_code")

    employee_code: Mapped[str] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=False,
        index=True,
    )

    assignment_code: Mapped[str] = mapped_column(String(80), nullable=False)
    assignment_id = synonym("assignment_code")

    user_name: Mapped[str] = mapped_column(
        String(DBConstants.USER_NAME_LENGTH),
        nullable=False,
    )

    action: Mapped[str] = mapped_column(
        String(DBConstants.CHECKPOINT_ASSIGNMENT_CHANGE_ACTION_LENGTH),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
