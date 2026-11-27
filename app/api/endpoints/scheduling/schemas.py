"""Request schemas shared by design, legacy and roster endpoints."""
from datetime import date
from typing import Literal
from pydantic import BaseModel, Field, model_validator
from app.api.endpoints import attendance_schedules as legacy
from .common import Scope, LocationType

class DesignInput(legacy.ScheduleInput):
    is_active:bool=True
    expected_version:int|None=None
    reason:str=Field(default='Create reusable design',min_length=8,max_length=500)


class GenerateInput(BaseModel):
    design_id:int
    start:date
    end:date


class Locations(BaseModel):
    checkin_location_type:LocationType|None=None
    checkin_location_id:int|None=Field(default=None,gt=0)
    checkout_location_type:LocationType|None=None
    checkout_location_id:int|None=Field(default=None,gt=0)
    @model_validator(mode='after')
    def location_pair(self):
        for p in ('checkin','checkout'):
            t=getattr(self,p+'_location_type');i=getattr(self,p+'_location_id')
            if (t=='REGISTERED')!=(i is not None): raise ValueError('Registered locations need a site; inherited/unregistered locations cannot have a site ID')
        return self


class DayInput(Locations):
    work_date:date
    employee_code:str|None=Field(default=None,max_length=6)
    day_type:Literal['WORK','OFF','HOLIDAY']
    shift_id:int|None=Field(default=None,gt=0)
    work_mode:Literal['ONSITE','WFH']|None=None
    planned_start_time:legacy.time|None=None
    planned_end_time:legacy.time|None=None
    reason:str|None=Field(default=None,max_length=255)
    @model_validator(mode='after')
    def work(self):
        legacy.ScheduleItemInput(match_type='DATE',specific_date=self.work_date,day_type=self.day_type,shift_id=self.shift_id,work_mode=self.work_mode,planned_start_time=self.planned_start_time,planned_end_time=self.planned_end_time,reason=self.reason)
        if self.day_type!='WORK' and (self.checkin_location_type or self.checkout_location_type): raise ValueError('Off days cannot specify locations')
        return self


class PlanInput(Locations):
    code:str=Field(min_length=1,max_length=30)
    name:str=Field(min_length=1,max_length=100)
    start:date
    end:date
    target_scope:Scope
    target_id:str=Field(min_length=1,max_length=20)
    source_design_id:int|None=None
    source_design_version:int|None=None
    is_active:bool=True
    expected_version:int|None=None
    reason:str=Field(default='Create operational calendar',min_length=8,max_length=500)
    items:list[DayInput]=Field(min_length=1,max_length=5000)
    @model_validator(mode='after')
    def defaults(self):
        if not self.code.strip() or not self.name.strip(): raise ValueError('Code and name required')
        if self.checkin_location_type is None or self.checkout_location_type is None: raise ValueError('Default location types are required')
        if (self.source_design_id is None)!=(self.source_design_version is None): raise ValueError('Source design and version must be paired')
        return self


class RosterMemberInput(BaseModel):
    employee_code:str=Field(min_length=1,max_length=20)
    effective_from:date
    effective_to:date


class RosterDayInput(DayInput):
    shift_sequence:int=Field(default=1,ge=1,le=12)


class RosterInput(PlanInput):
    members:list[RosterMemberInput]=Field(min_length=1,max_length=5000)
    items:list[RosterDayInput]=Field(min_length=1,max_length=10000)


class PublishRosterInput(BaseModel):
    expected_version:int=Field(ge=1)


class ReviseDayInput(BaseModel):
    expected_version:int=Field(ge=1)
    employee_code:str=Field(min_length=1,max_length=6)
    work_date:date
    reason:str=Field(min_length=8,max_length=500)
    items:list[RosterDayInput]=Field(min_length=1,max_length=12)
