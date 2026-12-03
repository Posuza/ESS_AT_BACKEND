# Scheduling code backend compatibility update

Target: SQLite after `cleanup_schedule_code_columns.py` and `remove_all_foreign_keys.py`. Apply while the backend is stopped. The patch is based on the supplied app(2).zip and schedule-day patch. Review local modifications before overwriting files. No database migration is run by this patch.

## Changes
- ORM models map canonical code columns; all three remaining SQLAlchemy ForeignKey declarations are removed. SQLite database triggers allocate immutable codes; the backend no longer supplies random/provisional persisted codes or attempts to rewrite them after insert. Trigger-produced values are refreshed before returning them.
- `code_lookup.py` resolves shift, shift template, schedule and schedule template references by code. Existing numeric path references remain supported. The existing `shift_id`, `template_id`, `design_id`, `source_design_id` and `schedule_session_id` payload names support string codes in the migrated scheduling paths; internal values are resolved to numeric keys before persistence. Existing frontend is not changed.
- Published day item lookup requires the requested employee, original work date, and current published version; existing attendance records retain the exact historical internal session reference. Read responses include day/item codes and item versions.
- Template items accept `schedule_template_item_code` for edits. Existing identical rules are reused when legacy clients omit the code; edited rules without a code may be allocated a new code. Deleted codes are not reused. The frontend must send item codes to preserve identity across arbitrary edits/reordering.
- A `SessionLocal` before-commit check verifies 20 formerly FK-protected references and six parent/child identity matches within the SQLite transaction. It checks the full relevant tables, not just new rows; a pre-existing orphan blocks commits until repaired. No automatic cascades. Direct SQLite/external writers bypass this protection. Other former non-FK references retain existing application checks. This is not a complete integrity guarantee for every table. The full-table checks should be benchmarked before production deployment.

## Important remaining work
Numeric primary keys and physical reference columns are still present. This patch is a transitional backend update, not the final code-only PK schema. Full removal of scheduling IDs and moving old session revisions to standalone log records require another coordinated database/backend migration, especially for attendance and readiness links. The public-code triggers installed in the previous database scripts depend on numeric keys; do not drop those keys manually. The frontend is not yet migrated. MySQL is not supported by this migration/allocator implementation.

## Verification
`python scripts/check_code_backend.py --db ../database/guts_ess_dev.db` (read-only).
`python -m compileall -q app scripts`
`python -c 'from app.main import app; print(len(app.openapi()["paths"]))'` (105 paths expected).
Run normal login, team workspace, template creation/editing, roster generation/publication, readiness and check-in/out on your local development system.
