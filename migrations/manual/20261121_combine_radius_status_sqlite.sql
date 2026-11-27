-- Run after the default-radius-status migration. Keep the color and label in
-- radius_status as #RRGGBB-Name, then remove the redundant color column.
UPDATE at_site_location
SET radius_status = COALESCE(NULLIF(TRIM(radius_status_color), ''), '#16a34a')
                    || '-' || COALESCE(NULLIF(TRIM(radius_status), ''), 'Green')
WHERE radius_status NOT GLOB '#??????-*';

ALTER TABLE at_site_location
  ADD COLUMN radius_status_combined VARCHAR(255) NOT NULL DEFAULT '#16a34a-Green';
UPDATE at_site_location SET radius_status_combined = radius_status;
ALTER TABLE at_site_location DROP COLUMN radius_status_color;
ALTER TABLE at_site_location DROP COLUMN radius_status;
ALTER TABLE at_site_location RENAME COLUMN radius_status_combined TO radius_status;
