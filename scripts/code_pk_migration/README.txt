ESS Attendance code-primary-key migration (SQLite)

Use with the backend stopped and DBeaver closed. Requires the previously applied
schedule-day and public-code migrations. Accepts the database before or after
code-column cleanup and FK removal. The bundled helpers run ONLY on a copy.

Preview:
  python3 migrate_code_primary_keys.py --db /path/to/guts_ess_dev.db
Create separate candidate and ID mapping report:
  python3 migrate_code_primary_keys.py --db /path/to/guts_ess_dev.db --apply

The live file is never overwritten. The candidate is guts_ess_dev_code_pk.db
and the JSON mapping is guts_ess_dev_code_pk.mapping.json. Keep both and the
original database. Do not connect the current backend to the candidate: ORM,
services, API and frontend still need a coordinated update.

16 entity tables get TEXT primary keys; logical references are converted and
indexed. All physical foreign keys are removed. The rolling-rule table gets
the parent schedule_code as its primary key. at_shifts becomes at_shift;
at_assignment_change becomes at_assignment_change_log. Shift/template name
columns and schedule item version/status are standardized. Live JSON template
and rolling shift references are converted. Historical JSON and action logs
are not rewritten. One missing optional source schedule ID (16) is recorded
in the mapping report and mapped to NULL. Existing employees already use
employee_code as PK; unrelated location, auth, organization and audit IDs remain.
Unmapped null-only rule/assignment reference columns are retained; the script
stops if they contain live data or if assignments or superseded day-item rows
require a specialized migration.

For new inserts, use BEGIN IMMEDIATE, read the relevant sequence counter,
supply prefix + next number (minimum six digits) as the PK, insert, then commit.
Triggers enforce the expected code and advance the counter. Do not increment
it before inserting. Day codes use D + employee_code + DDMMYYYY; day items
use parent code + '-' + next number. The backend must manage relationship
validation, version history and business rules in the same transaction.
