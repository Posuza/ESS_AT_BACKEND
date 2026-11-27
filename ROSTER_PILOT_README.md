# ESS roster scheduling pilot — SQLite development only

This patch implements the first stage of the simplified roster/session architecture. It is based on `ess-schedule-legacy-migration-backend.zip`, the previously supplied migrated database, and the status/history backend patch. Frontend is based on `src(8).zip` plus the previously supplied planning popup, list-header, daily-location and status-toggle patches.

## Install

1. Stop the FastAPI backend and Vite dev server. Back up source changes (commit or make a copy).
2. Extract backend archive in `GutsTimeAttance/backend`.
3. Run `python3 migrations/migrate_roster_sessions.py ../database/guts_ess_dev.db --apply` (replace the path with the database configured in your backend `.env`). This makes a timestamped SQLite backup and applies the additive migration. The command without `--apply` is preview only.
4. Run `python3 tests/test_roster_sessions.py ../database/guts_ess_dev.db` with the backend's Python environment. The included integration tests use disposable copies; fixture tests expect the supplied demo shift IDs, locations and department 7 employees.
5. Restart backend with the project's existing environment/command. Extract frontend archive into `GutsTimeAttance/frontend`, then `npx tsc -b --force && npm run dev -- --force`.
6. HR > Schedules > ตารางงานรุ่นใหม่ (ทดลอง). Create a roster, select employees and membership dates, generate shared days or import a design, customize specific days, save a draft and publish. Published sessions are visible through the roster detail table.

## What is included
- New `at_schedule_member` and `at_schedule_session` tables.
- `roster_managed` and `shift_sequence` columns; partial unique indexes for daily items.
- Nullable session references reserved in `at_time_record` and `at_work_readiness` (not written by the existing attendance workflow).
- HR-only draft creation/edit, multiple daily shifts, separate daily check-in/out locations, explicit member selection, draft item revision links, immutable published snapshots, cross-roster date conflicts and overnight working-time overlap checks.
- Publication retries with the same expected version are repeat-safe; publication is one SQLite transaction. Published rosters cannot be edited in the pilot.
- New rosters do not create legacy assignment projections and are excluded from the existing planning list. Existing attendance and checkpoint paths continue to use legacy scheduling.

## Not included / blockers
- NOT a live attendance cutover. Job readiness, check-in, checkout, reporting and payroll still use the legacy path. The new UI explicitly states this. Do not rely on pilot rosters to control employee attendance.
- No automatic migration of existing schedule assignment/override records into new rosters, no removal of legacy tables, no historical session backfill, no post-publication correction workflow, no field-level shift/time inheritance (individual day edits replace the day's shift list; locations can inherit), no multi-shift recurring design editor. No employee matrix at production scale.
- SQLite only; HR-only pilot; 1–31 days per roster, 5,000 members, 10,000 draft items, 100,000 published sessions per roster. No 50,000-employee load test or MySQL migration. Full API startup was blocked by missing `passlib` in the review environment; the complete frontend dependency tree was unavailable. TypeScript syntax and CSS parsing passed, but full project type checking/browser testing must be done locally.
- Existing old date/employee uniqueness is replaced by date/employee/shift-sequence uniqueness; legacy service still enforces one shift per date. Do not manually add multi-shift rows to legacy calendars.
- Snapshot data records schedule/shift names, resolved working datetimes and the original shift/location rules. It is not yet used to validate actual attendance. Snapshot records are read-only through the pilot API; database administrators can still alter them.

## Rollback
Stop the backend and frontend. Restore the original source files and timestamped database backup created by the migration. This reverts all changes since the backup; do not do this on a live database containing later attendance records without a data-preservation plan.
