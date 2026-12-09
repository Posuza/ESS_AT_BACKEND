from __future__ import annotations
from pydantic import AliasChoices

from datetime import date, datetime, time
from typing import Literal, Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.constants import DBConstants


def _to_minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def calculate_shift_duration_minutes(
    start_time: time,
    end_time: time,
    crosses_midnight: bool,
) -> int:
    start_minutes = _to_minutes(start_time)
    end_minutes = _to_minutes(end_time)

    if crosses_midnight:
        return DBConstants.SHIFT_MINUTES_PER_DAY - start_minutes + end_minutes

    return end_minutes - start_minutes


class ShiftBase(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    shift_code: str = Field(
        ...,
        min_length=1,
        max_length=DBConstants.SHIFT_CODE_LENGTH,
    )
    shift_name: str = Field(
        ...,
        min_length=1,
        max_length=DBConstants.SHIFT_NAME_LENGTH,
    )

    start_time: time
    end_time: time
    crosses_midnight: bool = False

    break_minutes: int = Field(
        default=0,
        ge=0,
        le=DBConstants.SHIFT_BREAK_MINUTES_MAX,
    )
    break_start_time: time | None = None
    break_end_time: time | None = None
    work_minutes: int = Field(
        ...,
        gt=0,
        le=DBConstants.SHIFT_WORK_MINUTES_MAX,
    )

    grace_in_minutes: int = Field(
        default=0,
        ge=0,
        le=DBConstants.SHIFT_GRACE_MINUTES_MAX,
    )
    grace_out_minutes: int = Field(
        default=0,
        ge=0,
        le=DBConstants.SHIFT_GRACE_MINUTES_MAX,
    )

    checkin_open_before_minutes: int = Field(
        default=0,
        ge=0,
        le=DBConstants.SHIFT_OPEN_WINDOW_MINUTES_MAX,
    )
    checkin_open_after_minutes: int = Field(
        default=0,
        ge=0,
        le=DBConstants.SHIFT_OPEN_WINDOW_MINUTES_MAX,
    )
    checkout_open_before_minutes: int = Field(
        default=0,
        ge=0,
        le=DBConstants.SHIFT_OPEN_WINDOW_MINUTES_MAX,
    )
    checkout_open_after_minutes: int = Field(
        default=0,
        ge=0,
        le=DBConstants.SHIFT_OPEN_WINDOW_MINUTES_MAX,
    )

    overtime_mode: Literal["NONE", "FIXED", "ADDITIONAL"] = "NONE"
    overtime_start_time: time | None = None
    overtime_end_time: time | None = None

    is_active: bool = True

    effective_from: date
    effective_to: date | None = None

    @model_validator(mode="after")
    def validate_shift_logic(self) -> "ShiftBase":
        if not self.crosses_midnight and self.end_time <= self.start_time:
            raise ValueError(
                "end_time must be greater than start_time when crosses_midnight is false"
            )

        is_rest = getattr(self, "shift_type", "WORK") in ("OFF", "HOLIDAY")
        if self.crosses_midnight and (self.end_time > self.start_time or (self.end_time == self.start_time and not is_rest)):
            raise ValueError(
                "end_time must be less than start_time when crosses_midnight is true"
            )

        shift_duration_minutes = calculate_shift_duration_minutes(
            start_time=self.start_time,
            end_time=self.end_time,
            crosses_midnight=self.crosses_midnight,
        )

        if self.break_minutes > shift_duration_minutes or (self.break_minutes == shift_duration_minutes and not is_rest):
            raise ValueError(
                "break_minutes must be less than total shift duration"
            )

        if (self.break_start_time is None) != (self.break_end_time is None):
            raise ValueError("Scheduled break requires both start and end times")
        if self.break_start_time is not None and self.break_end_time is not None:
            shift_start = _to_minutes(self.start_time)
            shift_end = shift_start + shift_duration_minutes
            break_start = _to_minutes(self.break_start_time)
            if self.crosses_midnight and break_start < shift_start:
                break_start += DBConstants.SHIFT_MINUTES_PER_DAY
            break_duration = (_to_minutes(self.break_end_time) - _to_minutes(self.break_start_time)) % DBConstants.SHIFT_MINUTES_PER_DAY
            if is_rest and break_duration == 0 and self.break_minutes == 1440:
                break_duration = 1440
            if not break_duration or break_start < shift_start or break_start + break_duration > shift_end or break_duration != self.break_minutes:
                raise ValueError("Scheduled break must be within the shift and match break_minutes")

        available_work_minutes = shift_duration_minutes - self.break_minutes
        if self.work_minutes > available_work_minutes:
            raise ValueError(
                "work_minutes must be less than or equal to shift duration minus break_minutes"
            )

        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError(
                "effective_to must be greater than or equal to effective_from"
            )

        if self.overtime_mode == "FIXED":
            if self.overtime_start_time is None or self.overtime_end_time is None:
                raise ValueError("FIXED overtime requires start and end times")
            if self.overtime_start_time == self.overtime_end_time:
                raise ValueError("overtime start and end times must differ")
        elif self.overtime_start_time is not None or self.overtime_end_time is not None:
            raise ValueError("overtime times are only allowed for FIXED mode")

        return self


class LegacyShiftCreate(ShiftBase):
    # Legacy clients may still send a code; the service always generates its own.
    shift_code: str = Field(default="", max_length=DBConstants.SHIFT_CODE_LENGTH)
    created_by: str = Field(
        ...,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    )


class ShiftCreate(LegacyShiftCreate):
    template_id: Annotated[str, Field(pattern=r"^(?:st|sht)[0-9]+$")] | None = Field(default=None, validation_alias=AliasChoices("shift_template_code", "template_id"))


class ShiftUpdate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    shift_code: str | None = Field(
        default=None,
        min_length=1,
        max_length=DBConstants.SHIFT_CODE_LENGTH,
    )
    shift_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=DBConstants.SHIFT_NAME_LENGTH,
    )

    is_active: bool | None = None

    start_time: time | None = None
    end_time: time | None = None
    crosses_midnight: bool | None = None

    break_minutes: int | None = Field(
        default=None,
        ge=0,
        le=DBConstants.SHIFT_BREAK_MINUTES_MAX,
    )
    break_start_time: time | None = None
    break_end_time: time | None = None
    work_minutes: int | None = Field(
        default=None,
        gt=0,
        le=DBConstants.SHIFT_WORK_MINUTES_MAX,
    )

    grace_in_minutes: int | None = Field(
        default=None,
        ge=0,
        le=DBConstants.SHIFT_GRACE_MINUTES_MAX,
    )
    grace_out_minutes: int | None = Field(
        default=None,
        ge=0,
        le=DBConstants.SHIFT_GRACE_MINUTES_MAX,
    )

    checkin_open_before_minutes: int | None = Field(
        default=None,
        ge=0,
        le=DBConstants.SHIFT_OPEN_WINDOW_MINUTES_MAX,
    )
    checkin_open_after_minutes: int | None = Field(
        default=None,
        ge=0,
        le=DBConstants.SHIFT_OPEN_WINDOW_MINUTES_MAX,
    )
    checkout_open_before_minutes: int | None = Field(
        default=None,
        ge=0,
        le=DBConstants.SHIFT_OPEN_WINDOW_MINUTES_MAX,
    )
    checkout_open_after_minutes: int | None = Field(
        default=None,
        ge=0,
        le=DBConstants.SHIFT_OPEN_WINDOW_MINUTES_MAX,
    )

    overtime_mode: Literal["NONE", "FIXED", "ADDITIONAL"] | None = None
    overtime_start_time: time | None = None
    overtime_end_time: time | None = None

    effective_from: date | None = None
    effective_to: date | None = None

    updated_by: str = Field(
        ...,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    )

    @model_validator(mode="after")
    def validate_effective_dates(self) -> "ShiftUpdate":
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_to < self.effective_from
        ):
            raise ValueError(
                "effective_to must be greater than or equal to effective_from"
            )

        return self


class ShiftAction(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    updated_by: str = Field(
        ...,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    )


class ShiftResponse(ShiftBase):
    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        str_strip_whitespace=True,
    )

    shift_id: str
    shift_template_code: str | None = None
    template_id: str | None = None
    mark_flag: bool
    created_at: datetime
    updated_at: datetime
    created_by: str
    updated_by: str | None = None


ShiftTemplateType = Literal["WORK", "OFF", "HOLIDAY", "OTHER"]

class ShiftTemplateBase(ShiftBase):
    # ESS_TEMPLATE_LOCATIONS_V1
    checkin_location_type: Literal["SPECIFIED", "UNSPECIFIED", "GROUP_ASSIGNMENT", "MULTI_GROUP_ASSIGNMENT"] | None = None
    checkin_location_id: int | None = Field(default=None, gt=0)
    checkin_group_code: str | None = Field(default=None, min_length=1, max_length=64)
    checkout_location_type: Literal["SPECIFIED", "UNSPECIFIED", "GROUP_ASSIGNMENT", "MULTI_GROUP_ASSIGNMENT"] | None = None
    checkout_location_id: int | None = Field(default=None, gt=0)
    checkout_group_code: str | None = Field(default=None, min_length=1, max_length=64)
    shift_type: ShiftTemplateType = "WORK"
    work_minutes: int = Field(..., ge=0, le=DBConstants.SHIFT_WORK_MINUTES_MAX)

    @model_validator(mode="after")
    def validate_template_type(self):
        if self.shift_type in ("OFF", "HOLIDAY"):
            duration = calculate_shift_duration_minutes(self.start_time, self.end_time, self.crosses_midnight)
            if not 0 < duration <= 1440 or self.work_minutes != 0 or self.break_minutes != duration:
                raise ValueError("OFF/HOLIDAY must have zero work and rest equal to the interval (maximum 24 hours)")
            if self.break_start_time != self.start_time or self.break_end_time != self.end_time:
                raise ValueError("OFF/HOLIDAY rest must match the selected interval")
            if self.overtime_mode != "NONE" or any(getattr(self, field) for field in ("grace_in_minutes", "grace_out_minutes", "checkin_open_before_minutes", "checkin_open_after_minutes", "checkout_open_before_minutes", "checkout_open_after_minutes")):
                raise ValueError("OFF/HOLIDAY cannot have attendance windows, grace or overtime")
        elif self.work_minutes <= 0:
            raise ValueError("Working templates require positive work minutes")
        return self

class ShiftTemplateCreate(ShiftTemplateBase):
    shift_code: str = Field(default="", max_length=DBConstants.SHIFT_CODE_LENGTH)
    created_by: str = Field(..., min_length=DBConstants.EMPLOYEE_CODE_LENGTH, max_length=DBConstants.EMPLOYEE_CODE_LENGTH)

class ShiftTemplateUpdate(ShiftUpdate):
    # ESS_TEMPLATE_LOCATIONS_V1
    checkin_location_type: Literal["SPECIFIED", "UNSPECIFIED", "GROUP_ASSIGNMENT", "MULTI_GROUP_ASSIGNMENT"] | None = None
    checkin_location_id: int | None = Field(default=None, gt=0)
    checkin_group_code: str | None = Field(default=None, min_length=1, max_length=64)
    checkout_location_type: Literal["SPECIFIED", "UNSPECIFIED", "GROUP_ASSIGNMENT", "MULTI_GROUP_ASSIGNMENT"] | None = None
    checkout_location_id: int | None = Field(default=None, gt=0)
    checkout_group_code: str | None = Field(default=None, min_length=1, max_length=64)
    shift_type: ShiftTemplateType | None = None
    work_minutes: int | None = Field(default=None, ge=0, le=DBConstants.SHIFT_WORK_MINUTES_MAX)

class ShiftTemplateResponse(ShiftTemplateBase):
    model_config = ConfigDict(from_attributes=True, extra="forbid", str_strip_whitespace=True)
    shift_id: str
    shift_template_code: str | None = None
    template_id: str | None = None
    mark_flag: bool
    created_at: datetime
    updated_at: datetime
    created_by: str
    updated_by: str | None = None
