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
    literal,
    case,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import Mapped, mapped_column, synonym, column_property

from app.core.constants import DBConstants
from app.core.orm import Base

IMAGE_TEXT_TYPE = Text().with_variant(LONGTEXT(), "mysql")




class TimeRecord(Base):
    __tablename__ = "at_time_record"
    # ESS_LOCATION_OT_V2
    checkin_location_status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'UNKNOWN'"))
    checkout_location_status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'UNKNOWN'"))
    planned_overtime_mode: Mapped[str | None] = mapped_column(Text, nullable=True)
    planned_overtime_start_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    planned_overtime_end_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # ESS_LIFECYCLE_FLAGS_V1
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    is_deleted: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # ESS_HR_METADATA_V1
    hr_remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    checkin_location_assignment_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    checkout_location_assignment_code: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("uq_time_record_session", "emp_shift_code", unique=True),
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
    # Legacy shift IDs are not stored in the new schema.
    shift_code = column_property(literal(None))
    shift_id = synonym("shift_code")

    work_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        index=True,
    )

    # Immutable planning snapshot captured when the first punch is written.
    planned_schedule_assign_id = column_property(literal(None))
    planned_schedule_code = column_property(literal(None))
    planned_schedule_id = synonym("planned_schedule_code")
    planned_schedule_item_code = column_property(literal(None))
    planned_schedule_item_id = synonym("planned_schedule_item_code")
    emp_shift_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    day_item_code = synonym("emp_shift_code")
    schedule_session_id = synonym("emp_shift_code")
    planned_override_id = column_property(literal(None))
    planned_day_type: Mapped[str | None] = mapped_column(String(10))
    planned_work_mode: Mapped[str | None] = mapped_column(String(10))
    planned_start_at: Mapped[datetime | None] = mapped_column(DateTime)
    planned_end_at: Mapped[datetime | None] = mapped_column(DateTime)

    checkin: Mapped[str | None] = mapped_column(
        String(DBConstants.CHECK_TIME_LENGTH),
        nullable=True,
    )

    checkin_location_type: Mapped[str | None] = mapped_column(Text)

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

    checkout_location_type: Mapped[str | None] = mapped_column(Text)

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

    # Cancellation state: preserve original punches and evidence.

    # Compatibility read expression; inactive or deleted is unavailable.
    is_void = column_property(case((is_active == 1, 0), else_=1))
    day_item_version = column_property(literal(None))

    # ============================================================
