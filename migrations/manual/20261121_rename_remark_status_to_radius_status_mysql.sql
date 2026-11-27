-- Back up the database before running. MySQL 8+.
-- Run during a maintenance window, coordinated with backend deployment.
-- Confirm table/column exist first:
-- SHOW COLUMNS FROM at_site_location LIKE 'remark_status';
-- Preserve all existing values by renaming rather than dropping the column.
ALTER TABLE at_site_location
  RENAME COLUMN remark_status TO radius_status;
-- Verify:
-- SELECT location_id, radius_status FROM at_site_location LIMIT 10;
