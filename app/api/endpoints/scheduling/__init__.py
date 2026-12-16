"""Canonical group scheduling API."""
from fastapi import APIRouter
from . import resolved_schedules, group_catalog, group_writes

router=APIRouter(prefix="/schedule-planning", tags=["schedule_planning"])
for module in (resolved_schedules, group_catalog, group_writes):
    router.include_router(module.router)
