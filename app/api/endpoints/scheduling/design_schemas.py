from collections import defaultdict
from datetime import date, time
from typing import Literal, Annotated
from pydantic import BaseModel, Field, model_validator

class ScheduleItemInput(BaseModel):
    schedule_template_item_code: str | None = Field(default=None, pattern=r"^(?:sti|schti)[0-9]+$")
    match_type: Literal["DATE", "WEEKDAY", "CYCLE_DAY"] = "WEEKDAY"
    specific_date: date | None = None
    cycle_week: int | None = Field(default=None, gt=0)
    weekday: int | None = Field(default=None, ge=1, le=7)
    day_type: Literal["WORK", "OFF", "HOLIDAY"]
    shift_code: Annotated[str, Field(pattern=r"^(?:st|sht)[0-9]+$")] | None = None
    work_mode: Literal["ONSITE", "WFH"] | None = None
    planned_start_time: time | None = None
    planned_end_time: time | None = None
    reason: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def valid_item(self) -> "ScheduleItemInput":
        if self.match_type == "DATE" and (self.specific_date is None or self.weekday is not None or self.cycle_week is not None):
            raise ValueError("A DATE item needs only specific_date")
        if self.match_type == "WEEKDAY" and (self.weekday is None or self.specific_date is not None or self.cycle_week is not None):
            raise ValueError("A WEEKDAY item needs only weekday")
        if self.match_type == "CYCLE_DAY" and (self.weekday is None or self.cycle_week is None or self.specific_date is not None):
            raise ValueError("A CYCLE_DAY item needs cycle_week and weekday")
        if self.day_type == "WORK":
            if self.shift_code is None:
                raise ValueError("A workday needs a shift")
        elif any(value is not None for value in (self.work_mode, self.planned_start_time, self.planned_end_time)):
            raise ValueError("A day off or holiday cannot have working mode or working-time overrides")
        return self


class ScheduleInput(BaseModel):
    schedule_code: str = Field(min_length=1, max_length=30)
    schedule_name: str = Field(min_length=1, max_length=100)
    period_type: Literal["DAY", "WEEK", "MONTH", "YEAR"] = "WEEK"
    period_count: int = Field(default=1, gt=0, le=100)
    design_type: Literal["FIXED", "CUSTOM"] = "FIXED"
    period_start: date | None = None
    period_end: date | None = None
    repeat_enabled: bool = True
    repeat_type: Literal["DAILY", "WEEKLY", "MONTHLY", "YEARLY"] | None = "WEEKLY"
    repeat_interval: int = Field(default=1, gt=0, le=100)
    lifecycle_status: Literal["DRAFT", "PENDING_APPROVAL", "APPROVED", "PUBLISHED"] = "PUBLISHED"
    items: list[ScheduleItemInput] = Field(min_length=1, max_length=366)

    @model_validator(mode="after")
    def valid_schedule(self) -> "ScheduleInput":
        if self.period_end is not None and (self.period_start is None or self.period_end < self.period_start):
            raise ValueError("A schedule period end needs an earlier period start")
        if not self.repeat_enabled and self.period_start is None:
            raise ValueError("A non-repeating schedule needs period_start")
        groups = defaultdict(list)
        for item in self.items:
            groups[(item.match_type, item.specific_date, item.cycle_week, item.weekday)].append(item)
        for slots in groups.values():
            if len(slots) > 12 or (len(slots) > 1 and any(i.day_type != "WORK" for i in slots)):
                raise ValueError("A day can have up to 12 working shifts, or one off/holiday rule")
        for item in self.items:
            if item.match_type != "CYCLE_DAY":
                continue
            if self.period_type == "WEEK" and (item.cycle_week or 0) <= self.period_count:
                continue
            if self.period_type == "MONTH" and (item.cycle_week or 0) <= 5:
                continue
            raise ValueError("Cycle day must fit a weekly cycle or the 1st–5th weekday of a month")
        return self


