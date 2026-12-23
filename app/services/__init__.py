"""Lazy service exports to avoid dependency cycles during application startup."""
from importlib import import_module

_EXPORTS = {
    "AuditLogService": "audit_logs",
    "DepartmentService": "departments",
    "DivisionsService": "divisions",
    "EmployeesService": "employees",
    "ImageStorageError": "image_storage",
    "ImageStorageService": "image_storage",
    "NamePrefixService": "name_prefixs",
    "PositionService": "positions",
    "RouteService": "route",
    "SiteLocationService": "site_location",
    "TimeRecordService": "time_record"
}

__all__ = list(_EXPORTS)


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{_EXPORTS[name]}", __name__), name)
    globals()[name] = value
    return value
