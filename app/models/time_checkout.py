from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import DECIMAL, Date, DateTime, Index, Integer, String, Text, text
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import Mapped, mapped_column, synonym

from app.core.constants import DBConstants
from app.core.orm import Base




class TimeCheckout(Base):
    """One immutable attendance checkout event per row, linked to the one check-in."""

    __tablename__ = "at_time_checkout"
    # ESS_LOCATION_OT_V2
    checkout_location_status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'UNKNOWN'"))
    # ESS_LIFECYCLE_FLAGS_V1
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    is_deleted: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # ESS_HR_METADATA_V1
    checkout_location_assignment_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (
        Index("ix_checkout_records_employee_work_date", "employee_code", "work_date"),
        Index("ix_checkout_records_parent_checkout", "time_record_code", "checkout"),
    )

    time_checkout_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    id = synonym("time_checkout_code")
    time_record_code: Mapped[str] = mapped_column(String(80), nullable=False)
    time_record_id = synonym("time_record_code")
    employee_code: Mapped[str] = mapped_column(String(DBConstants.EMPLOYEE_CODE_LENGTH), nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    checkout: Mapped[str] = mapped_column(String(DBConstants.CHECK_TIME_LENGTH), nullable=False)
    checkout_location_type: Mapped[str | None] = mapped_column(Text)
    checkout_location_id: Mapped[int | None] = mapped_column(Integer)
    checkout_lat: Mapped[Decimal | None] = mapped_column(DECIMAL(8, 6))
    checkout_lng: Mapped[Decimal | None] = mapped_column(DECIMAL(9, 6))
    gps_accuracy: Mapped[Decimal | None] = mapped_column(DECIMAL(8, 2))
    checkout_remark: Mapped[str | None] = mapped_column(String(DBConstants.REMARK_LENGTH))
    image_path: Mapped[str | None] = mapped_column(Text().with_variant(LONGTEXT(), "mysql"))
    request_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    created_by: Mapped[str] = mapped_column(String(DBConstants.EMPLOYEE_CODE_LENGTH), nullable=False)
