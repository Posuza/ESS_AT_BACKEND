"""Inputs for canonical group scheduling writes."""
from datetime import datetime, time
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
    ot_type: Literal["NONE", "FIXED"]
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
            raise ValueError("Fixed OT requires duration; NONE must omit duration")
        period = self.work_period.replace("_", "-")
        if not self.group_shift_code.endswith(f"-{period}-{self.version}"):
            raise ValueError("Shift code must include period and version")
        return self
