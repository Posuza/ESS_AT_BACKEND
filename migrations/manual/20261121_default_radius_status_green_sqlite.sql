-- Backfill existing locations and give direct SQLite inserts a Green default.
-- SQLite cannot change an existing column's DEFAULT in place, so replace only
-- this column. Other location columns, rows, and indexes remain intact.
UPDATE at_site_location
SET radius_status = 'Green'
WHERE radius_status IS NULL OR TRIM(radius_status) = '';

UPDATE at_site_location
SET radius_status_color = '#16a34a'
WHERE radius_status = 'Green'
  AND (radius_status_color IS NULL OR TRIM(radius_status_color) = '');

ALTER TABLE at_site_location
  ADD COLUMN radius_status_with_default VARCHAR(255) NOT NULL DEFAULT 'Green';
UPDATE at_site_location SET radius_status_with_default = radius_status;
ALTER TABLE at_site_location DROP COLUMN radius_status;
ALTER TABLE at_site_location RENAME COLUMN radius_status_with_default TO radius_status;
