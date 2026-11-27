from __future__ import annotations

from sqlalchemy import Boolean, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.orm import Base


class ActionRegistryRecord(Base):
    __tablename__ = "at_action_registry"

    action_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    action_name: Mapped[str] = mapped_column(String(160), nullable=False)
    action_json: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_code: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    resource_type: Mapped[str] = mapped_column(String(80), nullable=False)
    sensitivity: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'NORMAL'"))
    default_approval: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'BY_POLICY'"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
