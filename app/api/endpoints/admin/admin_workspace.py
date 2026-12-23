from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.dependencies.authorization.admin import admin_required
from app.api.dependencies.authorization.admin import require_admin
from app.core import get_db
from app.models.employees import Employees
from app.schemas.admin_catalog import AdminCatalogItem, AdminCatalogSection, AdminWorkspaceResponse, ShiftCatalogItem
from app.services.admin_catalog import get_admin_workspace_data, get_catalog_rows, get_group_shifts

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/catalog/{section}", response_model=list[AdminCatalogItem])
@admin_required(parameter="_current_admin")
def get_catalog_section(
    section: AdminCatalogSection,
    db: Session = Depends(get_db),
    _current_admin: Employees = None,
) -> list[dict]:
    return get_catalog_rows(db, section)


@router.get("/workspace", response_model=AdminWorkspaceResponse)
@admin_required(parameter="current_admin")
def get_admin_workspace(
    db: Session = Depends(get_db),
    current_admin: Employees = None,
) -> dict:
    return get_admin_workspace_data(db, current_admin.employee_code)


@router.get("/group-shifts", response_model=list[ShiftCatalogItem])
@admin_required(parameter="_current_admin")
def list_group_shifts(
    db: Session = Depends(get_db),
    _current_admin: Employees = None,
) -> list[dict]:
    return get_group_shifts(db)
