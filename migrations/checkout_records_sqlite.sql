-- Reference schema for SQLite test database; use Python migration to backfill.
CREATE TABLE IF NOT EXISTS at_time_checkout (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  time_record_id INTEGER NOT NULL REFERENCES at_time_record(time_record_id) ON DELETE RESTRICT,
  employee_code VARCHAR(6) NOT NULL,
  work_date DATE NOT NULL,
  checkout VARCHAR(20) NOT NULL,
  checkout_location_type VARCHAR(12),
  checkout_location_id INTEGER,
  checkout_lat DECIMAL(8,6),
  checkout_lng DECIMAL(9,6),
  gps_accuracy DECIMAL(8,2),
  checkout_remark VARCHAR(255),
  image_path TEXT,
  request_id VARCHAR(36) UNIQUE,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_by VARCHAR(6) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_checkout_records_employee_work_date
  ON at_time_checkout(employee_code, work_date);
CREATE INDEX IF NOT EXISTS ix_checkout_records_parent_checkout
  ON at_time_checkout(time_record_id, checkout);
