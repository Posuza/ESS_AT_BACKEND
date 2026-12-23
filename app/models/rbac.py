"""Shared position capability tables used for management visibility."""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.orm import Base


class RbacCapabilityGroup(Base):
    __tablename__ = "rbac_capability_groups"

    consumer_key: Mapped[str] = mapped_column(String, primary_key=True)
    group_key: Mapped[str] = mapped_column(String, primary_key=True)
    semantic_version: Mapped[int] = mapped_column(Integer, primary_key=True)


class RbacPositionMapping(Base):
    __tablename__ = "rbac_position_mapping"

    consumer_key: Mapped[str] = mapped_column(String, primary_key=True)
    position_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_key: Mapped[str] = mapped_column(String)
    semantic_version: Mapped[int] = mapped_column(Integer)
    state: Mapped[int] = mapped_column(Integer)
    effective_at: Mapped[datetime] = mapped_column(DateTime)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)
