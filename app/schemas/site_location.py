from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.core.constants import DBConstants


class SiteLocationBase(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    location_name: str = Field(
        ...,
        min_length=1,
        max_length=DBConstants.LOCATION_NAME_LENGTH,
    )

    latitude: Decimal = Field(
        ...,
        ge=Decimal("-90"),
        le=Decimal("90"),
    )

    longitude: Decimal = Field(
        ...,
        ge=Decimal("-180"),
        le=Decimal("180"),
    )

    radius_meter: int = Field(
        default=DBConstants.DEFAULT_RADIUS_METER,
        ge=0,
    )

    grace_meter: int = Field(
        default=DBConstants.DEFAULT_GRACE_METER,
        ge=0,
    )

    remark: str | None = Field(
        default=None,
        max_length=DBConstants.LOCATION_DETAIL_LENGTH,
        validation_alias=AliasChoices("remark", "location_detail"),
    )

    radius_status: str | None = Field(
        default=DBConstants.DEFAULT_RADIUS_STATUS,
        max_length=DBConstants.LOCATION_DETAIL_LENGTH,
        validation_alias=AliasChoices("radius_status", "remark_status"),
    )

    radius_status_color: str | None = Field(
        default=None,
        pattern=r"^#[0-9a-fA-F]{6}$",
    )

    is_active: bool = True


class SiteLocationCreate(SiteLocationBase):
    created_by: str | None = Field(
        default=None,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    )


class SiteLocationUpdate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    location_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=DBConstants.LOCATION_NAME_LENGTH,
    )

    latitude: Decimal | None = Field(
        default=None,
        ge=Decimal("-90"),
        le=Decimal("90"),
    )

    longitude: Decimal | None = Field(
        default=None,
        ge=Decimal("-180"),
        le=Decimal("180"),
    )

    radius_meter: int | None = Field(
        default=None,
        ge=0,
    )

    grace_meter: int | None = Field(
        default=None,
        ge=0,
    )

    remark: str | None = Field(
        default=None,
        max_length=DBConstants.LOCATION_DETAIL_LENGTH,
        validation_alias=AliasChoices("remark", "location_detail"),
    )

    radius_status: str | None = Field(
        default=None,
        max_length=DBConstants.LOCATION_DETAIL_LENGTH,
        validation_alias=AliasChoices("radius_status", "remark_status"),
    )

    radius_status_color: str | None = Field(
        default=None,
        pattern=r"^#[0-9a-fA-F]{6}$",
    )

    is_active: bool | None = None

    updated_by: str | None = Field(
        default=None,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    )


class SiteLocationAction(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    updated_by: str = Field(
        ...,
        min_length=DBConstants.EMPLOYEE_CODE_LENGTH,
        max_length=DBConstants.EMPLOYEE_CODE_LENGTH,
    )


class SiteLocationResponse(SiteLocationBase):
    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
    )

    location_id: int
    created_at: datetime
    updated_at: datetime
    created_by: str
    updated_by: str | None = None
    location_detail: str | None = None
