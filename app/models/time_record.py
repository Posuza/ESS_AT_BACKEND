# app/models/time_record.py

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    DECIMAL,
    Date,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import Mapped, mapped_column, synonym

from app.core.constants import DBConstants
from app.core.orm import Base

IMAGE_TEXT_TYPE = Text().with_variant(LONGTEXT(), "mysql")


class TimeRecord(Base):
    __tablename__ = "at_time_record"

    __table_args__ = (
        Index(
            "ix_time_record_employee_open_lookup",
            "employee_code",
            "checkout",
            "work_date",
        ),
        Index(
            "ix_time_record_employee_work_date",
            "employee_code",
            "work_date",
            "time_record_code",
        ),
        Index(
            "ix_time_record_checkin_location_work_date",
            "checkin_location_id",
            "work_date",
        ),
        Index(
            "ix_time_record_checkout_location_work_date",
            "checkout_location_id",
            "work_date",
        ),
    )

    time_record_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    time_record_id = synonym("time_record_code")

    employee_code: Mapped[str] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=False,
        index=True,
    )

    # เก็บกะที่ใช้ตรวจเวลาสำหรับรายการใหม่
    # nullable เพื่อรองรับข้อมูลเก่าที่ไม่มี shift_id
    shift_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    shift_id = synonym("shift_code")

    work_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        index=True,
    )

    # Immutable planning snapshot captured when the first punch is written.
    planned_schedule_assign_id: Mapped[int | None] = mapped_column(Integer)
    planned_schedule_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    planned_schedule_id = synonym("planned_schedule_code")
    planned_schedule_item_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    planned_schedule_item_id = synonym("planned_schedule_item_code")
    day_item_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    schedule_session_id = synonym("day_item_code")
    planned_override_id: Mapped[int | None] = mapped_column(Integer)
    planned_day_type: Mapped[str | None] = mapped_column(String(10))
    planned_work_mode: Mapped[str | None] = mapped_column(String(10))
    planned_start_at: Mapped[datetime | None] = mapped_column(DateTime)
    planned_end_at: Mapped[datetime | None] = mapped_column(DateTime)

    checkin: Mapped[str | None] = mapped_column(
        String(DBConstants.CHECK_TIME_LENGTH),
        nullable=True,
    )

    checkin_location_type: Mapped[str | None] = mapped_column(String(12))

    checkin_location_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        index=True,
    )

    checkin_lat: Mapped[Decimal | None] = mapped_column(
        DECIMAL(8, 6),
        nullable=True,
    )

    checkin_lng: Mapped[Decimal | None] = mapped_column(
        DECIMAL(9, 6),
        nullable=True,
    )

    checkin_remark: Mapped[str | None] = mapped_column(
        String(DBConstants.REMARK_LENGTH),
        nullable=True,
    )

    # ============================================================
    # Paths for saved images; older records may contain Base64.
    # ============================================================

    images_checkin_1: Mapped[str | None] = mapped_column(
        IMAGE_TEXT_TYPE,
        nullable=True,
    )

    images_checkin_2: Mapped[str | None] = mapped_column(
        IMAGE_TEXT_TYPE,
        nullable=True,
    )

    checkout: Mapped[str | None] = mapped_column(
        String(DBConstants.CHECK_TIME_LENGTH),
        nullable=True,
    )

    checkout_location_type: Mapped[str | None] = mapped_column(String(12))

    checkout_location_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        index=True,
    )

    checkout_lat: Mapped[Decimal | None] = mapped_column(
        DECIMAL(8, 6),
        nullable=True,
    )

    checkout_lng: Mapped[Decimal | None] = mapped_column(
        DECIMAL(9, 6),
        nullable=True,
    )

    checkout_remark: Mapped[str | None] = mapped_column(
        String(DBConstants.REMARK_LENGTH),
        nullable=True,
    )

    images_checkout_1: Mapped[str | None] = mapped_column(
        IMAGE_TEXT_TYPE,
        nullable=True,
    )

    images_checkout_2: Mapped[str | None] = mapped_column(
        IMAGE_TEXT_TYPE,
        nullable=True,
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
        index=True,
    )

    updated_by: Mapped[str | None] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=True,
        index=True,
    )

    day_item_version: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # ============================================================
