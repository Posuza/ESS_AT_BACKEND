from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.orm import Base


class ActionLogRecord(Base):
    __tablename__ = "at_action_logs"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    action_instance_id: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_id: Mapped[int | None] = mapped_column(BigInteger)
    policy_assignment_id: Mapped[str | None] = mapped_column(String(32))
    authority_id: Mapped[str | None] = mapped_column(String(32))
    action_code: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    actor_employee_code: Mapped[str] = mapped_column(String(64), nullable=False)
    on_behalf_of_employee_code: Mapped[str | None] = mapped_column(String(64))
    resource_type: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    target_employee_code: Mapped[str | None] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
