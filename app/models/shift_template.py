from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    FetchedValue,
    Integer,
    String,
    Time,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, synonym

from app.core.constants import DBConstants
from app.core.orm import LegacyBase


class ShiftTemplate(LegacyBase):
    __tablename__ = "at_shift_template"
    __table_args__ = {"implicit_returning": False}

    shift_template_code: Mapped[str] = mapped_column(String(80), primary_key=True, nullable=False)
    shift_id = synonym("shift_template_code")

    shift_template_name: Mapped[str] = mapped_column(String(100), nullable=False)
    shift_name = synonym("shift_template_name")

    shift_type: Mapped[str] = mapped_column(String(10), nullable=False, default="WORK", server_default=text("'WORK'"))

    start_time: Mapped[time] = mapped_column(
        Time,
        nullable=False,
    )
    end_time: Mapped[time] = mapped_column(
        Time,
        nullable=False,
    )

    crosses_midnight: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("0"),
    )

    break_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    break_start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    break_end_time: Mapped[time | None] = mapped_column(Time, nullable=True)

    work_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    grace_in_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    grace_out_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    checkin_open_before_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    checkin_open_after_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    checkout_open_before_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    checkout_open_after_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    overtime_mode: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="NONE",
        server_default=text("'NONE'"),
    )
    overtime_start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    overtime_end_time: Mapped[time | None] = mapped_column(Time, nullable=True)

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
    )

    mark_flag: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("0"),
    )

    effective_from: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )
    effective_to: Mapped[date | None] = mapped_column(
        Date,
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
    )
    updated_by: Mapped[str | None] = mapped_column(
        String(DBConstants.EMPLOYEE_CODE_LENGTH),
        nullable=True,
    )

    # ESS_TEMPLATE_LOCATIONS_V1
    checkin_location_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checkin_location_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checkin_group_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checkout_location_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checkout_location_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checkout_group_code: Mapped[str | None] = mapped_column(String(64), nullable=True)

    shift_code = synonym("shift_template_code")
