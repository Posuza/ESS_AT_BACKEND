-- Preserve existing location notes and add a separate free-text status note.
-- Run once on MySQL 8.0+ after backing up at_site_location.
ALTER TABLE at_site_location
  RENAME COLUMN location_detail TO remark,
  ADD COLUMN remark_status VARCHAR(255) NULL AFTER remark;
