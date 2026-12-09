from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Index, Integer, String, cast, text
from sqlalchemy.dialects.mysql import DECIMAL, SMALLINT
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, synonym

from app.core.constants import DBConstants
from app.core.orm import Base


class SiteLocation(Base):
    __tablename__ = "at_site_location"

    __table_args__ = (
        Index("ux_site_location_code", "location_code", unique=True),
        Index(
            "ix_site_location_lookup",
            "is_active",
            "location_id",
        ),
    )

    location_id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )

    # Allocated by the SQLite site-code trigger; refreshed after commit.
    location_code: Mapped[str | None] = mapped_column(String(32), nullable=True, server_default=text("NULL"))

    location_name: Mapped[str] = mapped_column(
        String(DBConstants.LOCATION_NAME_LENGTH),
        nullable=False,
        index=True,
    )

    latitude: Mapped[Decimal] = mapped_column(
        DECIMAL(8, 6),
        nullable=False,
    )

    longitude: Mapped[Decimal] = mapped_column(
        DECIMAL(9, 6),
        nullable=False,
    )

    radius_meter: Mapped[int] = mapped_column(
        SMALLINT(unsigned=True),
        nullable=False,
        default=DBConstants.DEFAULT_RADIUS_METER,
        server_default=text(str(DBConstants.DEFAULT_RADIUS_METER)),
    )

    grace_meter: Mapped[int] = mapped_column(
        SMALLINT(unsigned=True),
        nullable=False,
        default=DBConstants.DEFAULT_GRACE_METER,
        server_default=text(str(DBConstants.DEFAULT_GRACE_METER)),
    )

    remark: Mapped[str | None] = mapped_column(
        String(DBConstants.LOCATION_DETAIL_LENGTH),
        nullable=True,
    )

    # Older attendance and patrol responses still use this name.
    location_detail = synonym("remark")

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
    )

    created_by: Mapped[str] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=False,
    )

    updated_by: Mapped[str | None] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=True,
    )

    # Legacy patrol responses still expose a code. It is derived from the
    # primary key; attendance and the database no longer store a second code.
    @hybrid_property
    def contract_code(self) -> str:
        return str(self.location_id)

    @contract_code.expression
    def contract_code(cls):
        return cast(cls.location_id, String)

    @property
    def by_contract(self) -> None:
        return None
