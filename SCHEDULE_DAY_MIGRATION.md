# Attendance schedule day storage migration (SQLite)

This is a focused migration of actual published schedule storage. It does not replace authentication, general audit logging, frontend styling or existing route authorization. Apply to the backend built from app(2).zip and subsequent dependency cleanup. Stop all backend processes/workers and close database editors before migration. Do not run on MySQL; the existing roster publication services are SQLite-only.

## Changes
- Rename shift templates and schedule design tables to `at_shift_template`, `at_schedule_template`, `at_schedule_template_item`.
- Rename `at_schedule_session` to `at_schedule_day_item` without changing session_id, historical rules, or the existing attendance/readiness API names. SQLite updates foreign key targets on rename.
- Add `at_schedule_day` (unique employee/date), `at_schedule_day_log`, and `at_schedule_day_item_log`.
- Add day FK, frozen reason, and individual check-in/out window columns to each item. Existing rule snapshots remain authoritative for current attendance calculations. Historical reason text is copied from the legacy source item available at migration time.
- New publication, rolling generation and future-day revision write days, items and history in the caller's transaction. Revision supersedes old item versions instead of deleting them. Existing safeguards against revising used sessions remain. Current revision API still accepts a full replacement list for a future day.
- Multiple template work rules for a matching date/weekday/cycle are supported by the backend, up to 12 slots per selector. Off/holiday must be alone. The optional targeted frontend script preserves generated shift sequences in the existing roster calendar. It does not redesign the template editor; that editor still has a single rule per selector in the supplied source.
- Existing draft/rolling compatibility: `at_shifts`, `at_schedule`, `at_schedule_item`, `at_schedule_member`, `at_schedule_rolling_rule` remain required by the current authoring and rolling workflow. Do not drop them. This is not a complete removal of those tables. Off/holiday sessions also remain as non-working items for existing APIs. Old session/design API and column identifiers remain stable. Other external scripts querying the renamed physical tables must be updated separately.

## Installation
From `~/Desktop/ess_ta/backend`, with the server stopped:
1. Back up app and scripts, extract the patch in the backend root. Review locally modified source files before overwriting.
2. `.venv/bin/python3 scripts/migrate_schedule_days.py --db ../database/guts_ess_dev.db` (preview migrates an in-memory copy, does not write the source).
3. `.venv/bin/python3 scripts/migrate_schedule_days.py --db ../database/guts_ess_dev.db --apply` (creates SQLite backup beside the original and runs migration transactionally).
4. `.venv/bin/python3 scripts/update_schedule_days_frontend.py --apply` (only necessary for multiple generated template slots; checks exact original source before modifying; skip if already applied).
5. `.venv/bin/python3 -m compileall -q app scripts` then `.venv/bin/python3 -c 'from app.main import app; print(len(app.openapi()["paths"]))'` and start Uvicorn as before.

Do not run the old audit or scheduling migration scripts after this migration. The `at_auditlog` table is not modified. If rollback is necessary, restore the paired pre-migration database and source backup while the backend is stopped. Preserve a copy of any post-migration database first; restoring the old backup loses later writes.

## Verification performed
Using uploaded `guts_ess_dev.db` on a separate copy: migration preview, actual apply, repeated preview (idempotent), original 104 session rows and original attendance/readiness records compared exactly, foreign key/integrity checks passed. 103 days, 104 items, 103 day migration baselines, 104 item migration baselines, 21 shift templates, 21 schedule templates, 478 template rules, 32 linked time records and 40 linked readiness rows. No synthetic pre-migration change events invented; baselines are marked MIGRATED. Isolated real SQLAlchemy scheduling-domain calls passed rolling publication, future-day revision to two slots, independent-location two-slot draft publication, transactional rollback, and multi-slot template calendar generation. Python compilation passed. Full authenticated app startup and frontend build not tested (crypto dependencies/project package manifests unavailable in this environment). MySQL not tested/supported by this migration.
