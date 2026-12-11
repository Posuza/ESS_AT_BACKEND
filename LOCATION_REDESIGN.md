# Location redesign — staged implementation

This branch introduces isolated target table definitions and query helpers.
It does NOT switch the existing endpoints, drop tables, apply migrations,
or change live attendance behavior.

## Migration and integration gates

- Inventory live SQLite/MySQL schema, backup, and verify integrity.
- Expand old assignment snapshots into direct employee/location pairs only
  where active membership, site and current validity agree. Do not turn
  temporary, special, abnormal, expired or future-dated grants into permanent
  permissions automatically; require explicit review of those records.
- Preserve old assignment codes and historical references through a mapping
  or archive; allocate unique new codes for expanded pairs.
- Preserve the full dedicated history in at_auditlog.action with structured
  JSON and original timestamps. Verify MySQL TEXT byte limits before copying;
  abort rather than truncate. Preserve source actor and record identity.
- Replace group CRUD with scoped employee assignment and unassigned CRUD.
  Authorize team scope on every read/write; HR full access. Use existing
  writer lock and code sequence helpers. Make mutations and history atomic.
- Reject expired/cancelled permission edits; revoke rather than delete.
- Integrate the target queries with attendance geofence validation; an
  unrestricted permission bypasses geography only, not identity or timing.
- Change legacy group scheduling resolution to direct employee assignments
  only after reviewing any saved group restrictions. Keep history immutable.
- Coordinate frontend cutover and test both SQLite and MySQL before retiring
  at_user_group and at_location_assignment_log.

The proposed fields follow existing code keys, with no numeric ID, no
regular assignment dates or note, and no unrestricted start date.
Reference checks and final DDL integration remain pending.
