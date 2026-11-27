"""Compatibility entrypoint for the scheduling API."""
from app.api.endpoints.scheduling import router
from app.api.endpoints.scheduling.common import *  # noqa: F401,F403
from app.api.endpoints.scheduling.schemas import *  # noqa: F401,F403
from app.api.endpoints.scheduling.designs import design_data, get_design, list_designs, save_design, generate_rows, generate
from app.api.endpoints.scheduling.legacy_plans import fields, day_data, plan_data, get_plan, list_plans, save_plan
from app.api.endpoints.scheduling.rosters import list_rosters, get_roster, save_roster, publish_roster, list_roster_sessions
