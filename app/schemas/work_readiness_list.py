from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ReadyEmployee(BaseModel):
    employee_code: str
    first_name: str
    last_name: str
    field_id: int | None
    department_id: int | None
    division_id: int | None
    field_name: str | None
    department_name: str | None
    division_name: str | None
    zone_name: str | None
    route_name: str | None
    position_name: str | None
    ready: bool
    status: str
    remark: str | None
    ready_at: str | None
    created_at: str | None
    updated_at: str | None


class ReadinessListQuery(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    search: str = Field(default="", max_length=200)
    status: Literal["all", "ready", "not_ready", "none"] = "all"
    field_name: str | None = None
    department_name: str | None = None
    division_name: str | None = None
    route_name: str | None = None
    prefer_own_department: bool = False


class ReadyEmployeeList(BaseModel):
    as_of: str
    employees: list[ReadyEmployee]
    total: int = 0
    page: int = 1
    page_size: int = 20
    filter_options: dict[str, list[str]] = Field(default_factory=dict)
    effective_filters: dict[str, str] = Field(default_factory=dict)


class ReadinessHistoryEvent(BaseModel):
    readiness_id: str
    status: str
    remark: str | None
    submitted_at: str


class ReadinessLocation(BaseModel):
    location_id: int | None
    location_type: str
    location_name: str
    latitude: float | None
    longitude: float | None
    radius_meter: int | None
    grace_meter: int | None
    location_detail: str | None
    allowed_actions: list[str]


class ReadinessCheckoutEvent(BaseModel):
    id: str
    checkout: str
    checkout_location_name: str | None
    checkout_location: ReadinessLocation
    checkout_lat: float | None
    checkout_lng: float | None
    checkout_remark: str | None
    image_path: str | None


class ReadinessAttendanceRecord(BaseModel):
    time_record_id: str
    shift_name: str | None
    scheduled_start: str | None
    scheduled_end: str | None
    checkin: str | None
    checkout: str | None
    checkin_location_name: str | None
    checkout_location_name: str | None
    checkin_location: ReadinessLocation
    checkout_location: ReadinessLocation
    checkin_lat: float | None
    checkin_lng: float | None
    checkout_lat: float | None
    checkout_lng: float | None
    checkin_remark: str | None
    checkout_remark: str | None
    checkin_image: str | None
    checkout_image: str | None
    checkout_events: list[ReadinessCheckoutEvent]


class ReadyEmployeeDayDetail(BaseModel):
    employee_code: str
    work_date: str
    readiness_events: list[ReadinessHistoryEvent]
    attendance_access: bool
    attendance_records: list[ReadinessAttendanceRecord]


class WorkScope(BaseModel):
    field_id: int | None
    department_id: int | None
    division_id: int | None
