"""Request schemas shared by design, legacy and roster endpoints."""
from datetime import date
from typing import Literal, Annotated
from pydantic import BaseModel, Field, model_validator
from . import design_schemas as design_rules
from .common import Scope, LocationType

class DesignInput(design_rules.ScheduleInput):
    is_active:bool=True
    expected_version:int|None=None
    reason:str=Field(default='Create reusable design',min_length=8,max_length=500)


class GenerateInput(BaseModel):
    schedule_template_code:str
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
            if (t=='SPECIFIED')!=(i is not None): raise ValueError('Registered locations need a site; inherited/unregistered locations cannot have a site ID')
        return self


class DayInput(Locations):
    work_date:date
    employee_code:str|None=Field(default=None,max_length=6)
    day_type:Literal['WORK','OFF','HOLIDAY']
    shift_code:Annotated[str,Field(pattern=r"^sh[0-9]{6,}$")]|None=None
    work_mode:Literal['ONSITE','WFH']|None=None
    planned_start_time:design_rules.time|None=None
    planned_end_time:design_rules.time|None=None
    reason:str|None=Field(default=None,max_length=255)
    @model_validator(mode='after')
    def work(self):
        if self.day_type == 'WORK' and self.work_mode is None: raise ValueError('A workday needs a work mode')
        if self.day_type != 'WORK' and self.shift_code is not None: raise ValueError('Operational off/holiday shift references require employee schedule integration')
        design_rules.ScheduleItemInput(match_type='DATE',specific_date=self.work_date,day_type=self.day_type,shift_code=self.shift_code,work_mode=self.work_mode,planned_start_time=self.planned_start_time,planned_end_time=self.planned_end_time,reason=self.reason)
        if self.day_type!='WORK' and (self.checkin_location_type or self.checkout_location_type): raise ValueError('Off days cannot specify locations')
        return self


class PlanInput(Locations):
    code:str=Field(min_length=1,max_length=30)
    name:str=Field(min_length=1,max_length=100)
    start:date
    end:date
    target_scope:Scope
    target_id:str=Field(min_length=1,max_length=20)
    source_schedule_template_code:str|None=None
    source_design_version:int|None=None
    is_active:bool=True
    expected_version:int|None=None
    reason:str=Field(default='Create operational calendar',min_length=8,max_length=500)
    items:list[DayInput]=Field(min_length=1,max_length=5000)
    @model_validator(mode='after')
    def defaults(self):
        if not self.code.strip() or not self.name.strip(): raise ValueError('Code and name required')
        if self.checkin_location_type is None or self.checkout_location_type is None: raise ValueError('Default location types are required')
        if (self.source_schedule_template_code is None)!=(self.source_design_version is None): raise ValueError('Source design and version must be paired')
        return self


class RosterMemberInput(BaseModel):
    employee_code:str=Field(min_length=1,max_length=20)
    effective_from:date
    effective_to:date


class RosterDayInput(DayInput):
    shift_sequence:int=Field(default=1,ge=1,le=12)


class OverrideChanges(Locations):
    planned_start_time:design_rules.time|None=None
    planned_end_time:design_rules.time|None=None
    @model_validator(mode='after')
    def explicit_fields(self):
        fields=self.model_fields_set
        if not fields: raise ValueError('Select at least one override field')
        for prefix in ('checkin','checkout'):
            t=prefix+'_location_type'; i=prefix+'_location_id'
            if (t in fields)!=(i in fields) or (t in fields and getattr(self,t) is None):
                raise ValueError('Supply location type and ID together')
        return self

class DraftOverrideInput(BaseModel):
    employee_code:str=Field(min_length=1,max_length=6)
    effective_from:date
    effective_to:date
    shift_sequence:int=Field(default=1,ge=1,le=12)
    changes:OverrideChanges
    reason:str=Field(min_length=8,max_length=255)

class RosterInput(PlanInput):
    members:list[RosterMemberInput]=Field(min_length=1,max_length=5000)
    items:list[RosterDayInput]=Field(min_length=1,max_length=10000)
    overrides:list[DraftOverrideInput]=Field(default_factory=list,max_length=1000)


class PublishRosterInput(BaseModel):
    expected_version:int=Field(ge=1)


class ReviseDayInput(BaseModel):
    expected_version:int=Field(ge=1)
    employee_code:str=Field(min_length=1,max_length=6)
    work_date:date
    reason:str=Field(min_length=8,max_length=500)
    items:list[RosterDayInput]=Field(min_length=1,max_length=12)
