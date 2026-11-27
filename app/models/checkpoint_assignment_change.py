from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import DBConstants
from app.core.orm import Base


class CheckpointAssignmentChange(Base):
    __tablename__ = "at_assignment_change"

    checkpoint_assignment_change_id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )

    employee_code: Mapped[str] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=False,
        index=True,
    )

    assignment_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        index=True,
    )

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
