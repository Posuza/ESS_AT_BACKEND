"""Scheduling API router. Public paths remain stable."""
from fastapi import APIRouter
from . import designs, emp_shifts, resolved_schedules
router=APIRouter(prefix="/schedule-planning", tags=["schedule_planning"])
for module in (designs, emp_shifts, resolved_schedules):
    router.include_router(module.router)
