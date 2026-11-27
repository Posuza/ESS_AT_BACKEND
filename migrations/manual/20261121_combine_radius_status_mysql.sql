-- Run after the default-radius-status migration.
UPDATE at_site_location
SET radius_status = CONCAT(
    COALESCE(NULLIF(TRIM(radius_status_color), ''), '#16a34a'), '-',
    COALESCE(NULLIF(TRIM(radius_status), ''), 'Green')
)
WHERE radius_status NOT REGEXP '^#[0-9A-Fa-f]{6}-';

ALTER TABLE at_site_location
  MODIFY COLUMN radius_status VARCHAR(255) NOT NULL DEFAULT '#16a34a-Green',
  DROP COLUMN radius_status_color;
