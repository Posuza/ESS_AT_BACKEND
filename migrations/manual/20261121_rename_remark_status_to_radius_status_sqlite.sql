-- Apply once after site_location_remarks migration.
-- Renaming preserves the existing status text for every location.
ALTER TABLE at_site_location RENAME COLUMN remark_status TO radius_status;
