# Scheduling backend update

Baseline: app(3).zip. Extract from the backend project root, not from inside app/.
Back up your backend first; stop the server before extracting. No database migration or deletion is included. Old module paths are small compatibility facades, not separate implementations. Existing ORM model and shared schema conventions are retained. Do not remove the facades while legacy modules import them.

## Organization
- `app/api/endpoints/scheduling/`: shift routes, reusable designs, legacy operational planning (Organization), roster drafts/publication/list, revisions/history, shared access and request schemas.
- `app/services/scheduling/`: shift rules, recurrence, roster repository, validation, draft persistence, immutable session construction, publication, revisions, attendance schedule resolution and session selection.
- Attendance punch, readiness, checkout and checkpoint code remain in their existing modules. Existing API paths and permission checks remain in place.

## Additional API operations (prefix /api/schedule-planning/hr/rosters)
- `POST /{id}/preview`: body `{"expected_version": 1}`. Validates a **saved draft**, builds all employee sessions, checks conflicts, returns count, member_count and WORK/OFF/HOLIDAY counts. Read-only advisory; publication repeats validation under a write lock.
- `POST /{id}/revisions`: replace the complete shift list for **one future employee/date**. Body: `expected_version`, `employee_code`, `work_date` (YYYY-MM-DD), `reason` (8–500 characters), `items` (1–12 normal roster day items; each must match employee and date, contiguous `shift_sequence`). Use a single OFF/HOLIDAY item for a day off. Each WORK item includes shift_id, work_mode, optional planned_start_time/planned_end_time and optional location overrides. All prior sessions remain in the database; replacement sessions point to previous versions where applicable. The roster version increments. Rejects same-day/past changes, open check-in windows, stale versions, existing readiness/attendance, overlapping work and invalid membership. Do not use for historical payroll corrections.
- `GET /{id}/session-history?employee_code=...&work_date=YYYY-MM-DD&offset=0&limit=100`: current and superseded versions for one employee/date.
- `GET /{id}/history?offset=0&limit=50`: recorded roster audit events, plus actual publication metadata (separate from audit events). No synthetic history for imported records.
- Existing `GET /{id}/sessions` also returns shift IDs/codes, work mode, location IDs and session version/status fields; existing response fields remain.

Writes use existing HR schedule-management policy checks; reads use existing HR access checks. No new policy grants are created. This update does not include UI wiring for the four new operations. SQLite remains the supported roster database. Existing draft size and cross-roster date restrictions remain. Bulk correction, historical reconciliation, team roster cutover, multiple shifts in reusable design rules, and MySQL remain outside this update.

## Run tests from backend root
```
python3 -m compileall -q app
python3 tests/test_scheduling_workspace.py ../database/guts_ess_dev.db
python3 tests/test_session_attendance.py ../database/guts_ess_dev.db
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
Both integration test scripts use temporary database backups. In the review environment five new scheduling service tests and four prior attendance service tests passed. The existing 21 scheduling/shift OpenAPI operations matched the baseline and four were added; OpenAPI was generated with review-only fail-closed stand-ins for unavailable authentication dependencies. No such stand-ins are included in this ZIP. Real authentication, full startup and browser tests must be run locally.
