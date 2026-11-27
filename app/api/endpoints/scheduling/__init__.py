"""Scheduling API router. Public paths remain stable."""
from fastapi import APIRouter
from . import designs, legacy_plans, rosters, revisions
router=APIRouter(prefix="/schedule-planning", tags=["schedule_planning"])
for module in (designs, legacy_plans, rosters, revisions):
    router.include_router(module.router)
