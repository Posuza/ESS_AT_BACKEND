"""Inputs for canonical group scheduling writes."""
from datetime import date, datetime, time
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

class EmployeeGroupCreate(Input):
    employee_group_name: str = Field(min_length=1, max_length=255)

class EmployeeGroupUpdate(EmployeeGroupCreate):
    is_active: bool

class GroupShiftCreate(Input):
    group_shift_code: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9/_.-]+$")
    version: str = Field(pattern=r"^V[1-9][0-9]*$", max_length=20)
    work_period: Literal["FULL", "HALF_FIRST", "HALF_SECOND"]
    duration_type: Literal[24, 48]
    shift_name: str = Field(min_length=1, max_length=255)
    plan_check_in: time
    plan_check_out: time
    ot_type: Literal["NONE", "FIXED", "FLEXIBLE"]
    ot_duration: int | None = Field(default=None, ge=1, le=2880)
    effective_at: datetime

    @model_validator(mode="after")
    def validate_shift(self):
        if self.plan_check_in.tzinfo or self.plan_check_out.tzinfo or self.effective_at.tzinfo:
            raise ValueError("Use Bangkok-local times without UTC offsets")
        if self.plan_check_in == self.plan_check_out:
            raise ValueError("Equal start/end is ambiguous")
        if self.duration_type == 24 and self.plan_check_out < self.plan_check_in:
            raise ValueError("Overnight shift requires 48-hour duration type")
        if (self.ot_type == "FIXED") != (self.ot_duration is not None):
            raise ValueError("Fixed OT requires duration; NONE and FLEXIBLE must omit duration")
        period = self.work_period.replace("_", "-")
        if not self.group_shift_code.endswith(f"-{period}-{self.version}"):
            raise ValueError("Shift code must include period and version")
        return self


class CalendarCreate(Input):
    employee_group_code: str = Field(min_length=1, max_length=80)
    work_date: date
    day_type: Literal["WORK_FULL", "WORK_HALF_FIRST", "WORK_HALF_SECOND", "OFF", "HOLIDAY"]
    group_shift_code: str | None = Field(default=None, max_length=80)
    remark: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_day(self):
        if self.day_type.startswith("WORK_") != bool(self.group_shift_code):
            raise ValueError("Working days require a shift; off days must omit it")
        return self

class CalendarBulkCreate(Input):
    items: list[CalendarCreate] = Field(min_length=1, max_length=366)

    @model_validator(mode="after")
    def unique_days(self):
        keys = [(item.employee_group_code, item.work_date) for item in self.items]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate group/calendar dates")
        return self


class CalendarUpdate(CalendarCreate):
    # Compare the original row to prevent overwriting another HR user's edit.
    expected: CalendarCreate


class AssignmentCreate(Input):
    employee_code: str = Field(min_length=1, max_length=80)
    employee_group_code: str = Field(min_length=1, max_length=80)
    effective_at: datetime

    @model_validator(mode="after")
    def validate_date(self):
        if self.effective_at.tzinfo or self.effective_at.time() != time.min:
            raise ValueError("Assignment must start at Bangkok-local midnight")
        return self

class AdjustmentCreate(Input):
    assignment_code: str = Field(min_length=1, max_length=80)
    adjustment_type: Literal["LEAVE", "DAY_SWAP", "TIME_SWAP", "TIME_CHANGE", "OT_ADD", "OT_CHANGE", "OT_CANCEL", "OFF_DAY_SWAP"]
    from_calendar_item_code: str = Field(min_length=1, max_length=80)
    from_start_at: datetime | None = None
    from_end_at: datetime | None = None
    to_calendar_item_code: str | None = Field(default=None, max_length=80)
    to_start_at: datetime | None = None
    to_end_at: datetime | None = None
    ot_mode: Literal["FIXED", "NONE", "FLEXIBLE"] | None = None
    ot_duration: int | None = Field(default=None, ge=1, le=2880)
    reason: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def validate_intervals(self):
        for a,b in ((self.from_start_at,self.from_end_at),(self.to_start_at,self.to_end_at)):
            if (a is None) != (b is None):
                raise ValueError("Both interval boundaries are required")
            if a is not None and (a.tzinfo or b.tzinfo or b <= a):
                raise ValueError("Invalid Bangkok-local interval")
        kind = self.adjustment_type
        if kind in ("OT_ADD", "OT_CHANGE") and self.ot_mode == "FLEXIBLE":
            if self.to_calendar_item_code != self.from_calendar_item_code or self.to_start_at or self.ot_duration is not None or (kind == "OT_ADD" and self.from_start_at):
                raise ValueError("Flexible OT has no fixed destination interval or duration")
        elif kind in ("OT_ADD", "OT_CHANGE"):
            if (kind == "OT_ADD" and self.from_start_at is not None) or self.to_calendar_item_code != self.from_calendar_item_code or not self.to_start_at or self.ot_mode != "FIXED" or not self.ot_duration:
                raise ValueError("Fixed OT requires a destination interval on the same calendar day")
            if (self.to_end_at-self.to_start_at).total_seconds() != self.ot_duration*60:
                raise ValueError("OT duration mismatch")
        elif kind == "OT_CANCEL":
            if self.to_calendar_item_code or self.to_start_at or self.ot_mode not in (None, "NONE") or self.ot_duration:
                raise ValueError("OT cancellation requires an existing OT interval and no destination")
        else:
            if not self.from_start_at or self.ot_mode or self.ot_duration:
                raise ValueError("Working interval required; OT fields must be empty")
            if kind == "LEAVE":
                if self.to_calendar_item_code or self.to_start_at:
                    raise ValueError("Leave has no destination")
            elif not self.to_calendar_item_code or not self.to_start_at:
                raise ValueError("Swap/change requires a destination")
            elif kind in ("DAY_SWAP", "OFF_DAY_SWAP") and self.to_calendar_item_code == self.from_calendar_item_code:
                raise ValueError("Day swap requires distinct dates")
            elif kind == "TIME_CHANGE" and self.to_calendar_item_code != self.from_calendar_item_code:
                raise ValueError("Time change must stay on the same date")
            elif kind in ("DAY_SWAP","TIME_SWAP","OFF_DAY_SWAP") and self.from_end_at-self.from_start_at != self.to_end_at-self.to_start_at:
                raise ValueError("Swap must preserve clock duration")
        return self


class AdjustmentCancel(Input):
    reason: str = Field(min_length=3,max_length=2000)

    @model_validator(mode="after")
    def validate_reason(self):
        self.reason = self.reason.strip()
        if len(self.reason)<3:
            raise ValueError("Cancellation reason required")
        return self
