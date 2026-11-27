"""Compatibility facade for the scheduling domain. No duplicated business logic."""
from app.services.scheduling.roster_repository import LOC, ITEM, fail, now_day, rows, one, execute, insert, require_sqlite, get_roster
from app.services.scheduling.roster_validation import date_range, validate
from app.services.scheduling.session_builder import snapshot_site, make_sessions
from app.services.scheduling.roster_drafts import save
from app.services.scheduling.publication import publish, preview
