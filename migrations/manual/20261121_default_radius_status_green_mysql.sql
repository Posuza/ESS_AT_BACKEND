-- Run after the radius_status and radius_status_color migrations.
UPDATE at_site_location
SET radius_status = 'Green'
WHERE radius_status IS NULL OR TRIM(radius_status) = '';

UPDATE at_site_location
SET radius_status_color = '#16a34a'
WHERE radius_status = 'Green'
  AND (radius_status_color IS NULL OR TRIM(radius_status_color) = '');

ALTER TABLE at_site_location
  MODIFY COLUMN radius_status VARCHAR(255) NOT NULL DEFAULT 'Green';
