-- Reference DDL for MySQL 8. Run before deploying API code if not using
-- backend/scripts/migrate_checkout_logs.py --configured-db.
-- Historical backfill is performed by the Python migration script.
CREATE TABLE IF NOT EXISTS at_time_checkout (
  id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  time_record_id INT NOT NULL,
  employee_code VARCHAR(6) NOT NULL,
  work_date DATE NOT NULL,
  checkout VARCHAR(20) NOT NULL,
  checkout_location_type VARCHAR(12) NULL,
  checkout_location_id INT NULL,
  checkout_lat DECIMAL(8,6) NULL,
  checkout_lng DECIMAL(9,6) NULL,
  gps_accuracy DECIMAL(8,2) NULL,
  checkout_remark VARCHAR(255) NULL,
  image_path LONGTEXT NULL,
  request_id VARCHAR(36) NULL UNIQUE,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_by VARCHAR(6) NOT NULL,
  CONSTRAINT fk_checkout_records_time_record
    FOREIGN KEY (time_record_id) REFERENCES at_time_record(time_record_id),
  INDEX ix_checkout_records_employee_work_date (employee_code, work_date),
  INDEX ix_checkout_records_parent_checkout (time_record_id, checkout)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
