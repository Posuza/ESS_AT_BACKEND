from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class TimeCheckoutResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    time_checkout_code: str
    time_record_id: str
    time_record_code: str
    employee_code: str
    work_date: date
    checkout: str
    checkout_location_type: str | None = None
    checkout_location_id: int | None = None
    checkout_lat: Decimal | None = None
    checkout_lng: Decimal | None = None
    gps_accuracy: Decimal | None = None
    checkout_remark: str | None = None
    image_path: str | None = None
    created_at: datetime
    created_by: str
