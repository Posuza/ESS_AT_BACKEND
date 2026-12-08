from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class PositionBase(BaseModel):
    position_name: str = Field(..., max_length=150)
    is_active: bool = True
    position_detail: Optional[str] = Field(None, max_length=150)
    position_level: int = Field(default=0, ge=0)
    is_management: bool = False
    management_scope: Literal["ALL", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE", "AUTO", "NONE"] | None = None
    created_by: str = Field(..., max_length=6)


class PositionCreate(PositionBase):
    pass


class PositionUpdate(BaseModel):
    position_name: Optional[str] = Field(None, max_length=150)
    is_active: Optional[bool] = None
    position_detail: Optional[str] = Field(None, max_length=150)
    position_level: Optional[int] = Field(default=None, ge=0)
    is_management: Optional[bool] = None
    management_scope: Literal["ALL", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE", "AUTO", "NONE"] | None = None
    updated_by: str = Field(..., max_length=6)


class PositionResponse(PositionBase):
    position_id: int
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    updated_by: Optional[str]

    model_config = ConfigDict(from_attributes=True)


class PositionManagementSettings(BaseModel):
    position_level: int = Field(ge=0)
    is_management: bool
    management_scope: Literal["ALL", "FIELD", "DEPARTMENT", "DIVISION", "ROUTE", "AUTO", "NONE"] | None = None
