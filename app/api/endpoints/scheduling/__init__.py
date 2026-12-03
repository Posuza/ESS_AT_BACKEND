"""Scheduling API router. Public paths remain stable."""
from fastapi import APIRouter
from . import designs, rosters, revisions, rolling
router=APIRouter(prefix="/schedule-planning", tags=["schedule_planning"])
for module in (designs, rosters, revisions, rolling):
    router.include_router(module.router)
